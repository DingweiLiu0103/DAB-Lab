package dab.selection;

import java.io.*;
import java.nio.file.*;
import java.sql.*;
import java.time.LocalDate;
import java.util.*;
import java.util.regex.Pattern;
import java.util.stream.Collectors;
import static java.nio.charset.StandardCharsets.UTF_8;
import org.apache.commons.csv.*;
import org.apache.seatunnel.shade.com.fasterxml.jackson.databind.JsonNode;
import org.apache.seatunnel.shade.com.fasterxml.jackson.databind.ObjectMapper;

/** Match the bounded star join in dataforge.ingestion.operations. Reject incomplete batches. */
final class Selection {
    private static final int LIMIT = 20000, MAX_BYTES = 16 * 1024 * 1024;
    private static final Pattern NUMBER = Pattern.compile("-?(0|[1-9][0-9]{0,17})");
    private final JsonNode plan;
    private final Map<String, String> options;
    final String[] names;

    private static void require(boolean ok) {
        if (!ok) throw new IllegalArgumentException("Invalid selection");
    }

    Selection(Map<String, String> options) {
        this.options = options;
        try {
            plan = new ObjectMapper().readTree(Base64.getDecoder().decode(options.get("plan")));
        } catch (Exception invalid) {
            throw new IllegalArgumentException("Invalid plan");
        }
        require(options.get("run").matches("[a-f0-9]{32}"));
        require(plan.path("inputs").size() >= 1 && plan.path("inputs").size() <= 4);
        JsonNode fields = plan.path("output");
        require(fields.size() >= 1 && fields.size() <= 64);
        names = new String[fields.size()];
        for (int i = 0; i < names.length; i++) names[i] = fields.get(i).get("name").asText();
        require(new HashSet<>(Arrays.asList(names)).size() == names.length);
    }

    private static String ident(String key) {
        require(!key.isEmpty() && key.length() <= 128);
        return "\"" + key.replace("\"", "\"\"") + "\"";
    }

    private List<String[]> postgres(JsonNode spec, List<String> columns) throws Exception {
        String version = spec.get("version").asText();
        require(version.matches("[0-9a-f]{64}"));
        require("org.postgresql.Driver".equals(options.get("driver")));
        Path ref = Paths.get("/run/dab-readers", version + ".json");
        require(Files.isRegularFile(ref, LinkOption.NOFOLLOW_LINKS) && Files.size(ref) <= 65536);
        JsonNode account = new ObjectMapper().readTree(Files.readAllBytes(ref));
        String table = spec.get("table").asText();
        require(spec.get("source").equals(account.get("source")));
        Set<String> allowed = new HashSet<>();
        for (JsonNode c : account.path("tables").path(table)) allowed.add(c.asText());
        require(allowed.containsAll(columns));
        String[] parts = table.split("\\.", -1);
        require(parts.length == 2);
        String select = columns.stream().map(c -> "left(" + ident(c) + "::text,513)")
            .collect(Collectors.joining(","));
        String sql = "SELECT " + select + " FROM " + ident(parts[0]) + "." + ident(parts[1]);
        JsonNode period = spec.get("period");
        if (period != null) {
            String name = period.get("column").asText();
            require(columns.contains(name));
            sql += " WHERE " + ident(name) + " BETWEEN ? AND ?";
        }
        String host = account.get("host").asText();
        int port = account.get("port").asInt();
        String database = account.get("dbname").asText();
        require(host.matches("[A-Za-z0-9._-]+") && port > 0 && port <= 65535);
        require(database.matches("[A-Za-z0-9_-]+"));
        String url = "jdbc:postgresql://" + host + ":" + port + "/" + database;
        Properties props = new Properties();
        props.setProperty("user", account.get("user").asText());
        props.setProperty("password", account.get("password").asText());
        props.setProperty("connectTimeout", "5");
        props.setProperty("socketTimeout", "30");
        props.setProperty("sslmode", "verify-full");
        props.setProperty("sslrootcert", "/run/dab-readers/root.crt");
        props.setProperty("readOnly", "true");
        List<String[]> rows = new ArrayList<>();
        try (Connection db = new org.postgresql.Driver().connect(url, props)) {
            db.setReadOnly(true);
            db.setTransactionIsolation(Connection.TRANSACTION_REPEATABLE_READ);
            db.setAutoCommit(false);
            try (PreparedStatement stmt = db.prepareStatement(sql + " LIMIT 20001")) {
                stmt.setFetchSize(64);
                stmt.setQueryTimeout(25);
                if (period != null) {
                    stmt.setObject(1, LocalDate.parse(period.get("start").asText()));
                    stmt.setObject(2, LocalDate.parse(period.get("end").asText()));
                }
                try (ResultSet rs = stmt.executeQuery()) {
                    int bytes = 0;
                    while (rs.next()) {
                        require(rows.size() < LIMIT);
                        String[] row = new String[columns.size()];
                        for (int j = 0; j < row.length; j++) {
                            String v = Objects.toString(rs.getString(j + 1), "");
                            bytes += v.getBytes(UTF_8).length + 1;
                            require(bytes <= MAX_BYTES && v.codePointCount(0, v.length()) <= 512);
                            row[j] = v;
                        }
                        rows.add(row);
                    }
                }
            } finally {
                db.rollback();
            }
        }
        return rows;
    }

    private List<String[]> file(int i, List<String> columns) throws IOException {
        // Web already projected and date-filtered this batch's CSV.
        Path root = Paths.get("/inputs");
        Path path = root.resolve(options.get("run")).resolve(i + ".csv");
        require(path.toString().equals(options.get("file" + i)) && path.toRealPath().equals(path));
        require(Files.isRegularFile(path) && Files.size(path) <= MAX_BYTES);
        List<String[]> rows = new ArrayList<>();
        try (CSVParser parser = CSVParser.parse(path.toFile(), UTF_8, CSVFormat.RFC4180)) {
            for (CSVRecord record : parser) {
                require(record.size() == columns.size() && rows.size() < LIMIT);
                String[] row = new String[record.size()];
                for (int j = 0; j < row.length; j++) row[j] = record.get(j);
                if (record.getRecordNumber() == 1) require(columns.equals(Arrays.asList(row)));
                else rows.add(row);
            }
        }
        return rows;
    }

    private static int compare(String a, String b) {
        boolean x = NUMBER.matcher(a).matches(), y = NUMBER.matcher(b).matches();
        if (x != y) return x ? -1 : 1;
        return x ? Long.compare(Long.parseLong(a), Long.parseLong(b)) : text(a, b);
    }

    private static int text(String a, String b) {
        int i = 0;
        while (i < a.length() && i < b.length()) {
            int x = a.codePointAt(i), y = b.codePointAt(i);
            if (x != y) return Integer.compare(x, y);
            i += Character.charCount(x);
        }
        return Integer.compare(a.length(), b.length());
    }

    List<String[]> read() throws Exception {
        List<List<String>> schemas = new ArrayList<>();
        List<String[]> facts = null;
        List<Map<String, String[]>> lookups = new ArrayList<>();
        List<Integer> keys = new ArrayList<>();
        for (JsonNode source : plan.get("inputs")) {
            List<String> columns = new ArrayList<>();
            for (JsonNode c : source.get("columns")) columns.add(c.asText());
            require(!columns.isEmpty() && columns.size() <= 129);
            List<String[]> rows;
            switch (source.get("connector").asText()) {
                case "postgres": rows = postgres(source, columns); break;
                case "project_csv": rows = file(schemas.size(), columns); break;
                default: throw new IllegalArgumentException("Unsupported source");
            }
            require(!rows.isEmpty());
            if (facts == null) facts = rows;
            else {
                JsonNode join = source.get("join");
                int key = columns.indexOf(join.get("right").asText());
                keys.add(schemas.get(0).indexOf(join.get("left").asText()));
                Map<String, String[]> dim = new HashMap<>();
                for (String[] row : rows) require(!row[key].isEmpty() && dim.put(row[key], row) == null);
                lookups.add(dim);
            }
            schemas.add(columns);
        }
        List<String[]> result = new ArrayList<>();
        int bytes = 0;
        for (String[] fact : facts) {
            String[][] group = new String[schemas.size()][];
            group[0] = fact;
            for (int i = 0; i < keys.size(); i++) {
                group[i+1] = lookups.get(i).get(fact[keys.get(i)]);
                require(group[i+1] != null);
            }
            String[] out = new String[names.length];
            int n = 0;
            for (JsonNode field : plan.get("output")) {
                int index = field.get("index").asInt();
                String v = group[index][schemas.get(index).indexOf(field.get("column").asText())];
                bytes += v.getBytes(UTF_8).length + 1;
                require(bytes <= MAX_BYTES);
                out[n++] = v;
            }
            result.add(out);
        }
        int order = Arrays.asList(names).indexOf(plan.get("order").asText());
        require(order >= 0);
        result.sort((a, b) -> {
            int cmp = compare(a[order], b[order]);
            for (int i = 0; cmp == 0 && i < names.length; i++) cmp = text(a[i], b[i]);
            return cmp;
        });
        return result;
    }
}
