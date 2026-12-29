package dab.selection;

import java.io.Serializable;
import java.util.*;
import org.apache.seatunnel.api.configuration.*;
import org.apache.seatunnel.api.configuration.util.OptionRule;
import org.apache.seatunnel.api.source.*;
import org.apache.seatunnel.api.table.catalog.*;
import org.apache.seatunnel.api.table.connector.TableSource;
import org.apache.seatunnel.api.table.factory.*;
import org.apache.seatunnel.api.table.type.*;
import org.apache.seatunnel.connectors.seatunnel.common.source.*;

/** Single, bounded, read-only source. No connection secrets in serialized configuration. */
public final class SelectionFactory implements TableSourceFactory {
    private static final String NAME = "DabSelection";
    private static Option<String> field(String name) {
        return Options.key(name).stringType().noDefaultValue();
    }

    public String factoryIdentifier() { return NAME; }
    public Class<? extends SeaTunnelSource> getSourceClass() { return Source.class; }
    public OptionRule optionRule() {
        return OptionRule.builder().required(field("run"), field("plan"))
            .optional(field("driver"), field("file0"), field("file1"), field("file2"), field("file3")).build();
    }

    @SuppressWarnings("unchecked")
    public <T, S extends SourceSplit, R extends Serializable> TableSource<T, S, R> createSource(
            TableSourceFactoryContext context) {
        Source source = new Source(context.getOptions().toMap());
        return () -> (SeaTunnelSource<T, S, R>) source;
    }

    public static final class Source extends AbstractSingleSplitSource<SeaTunnelRow> {
        private final Map<String, String> options;
        Source(Map<String, String> options) { this.options = new HashMap<>(options); }
        public String getPluginName() { return NAME; }
        public Boundedness getBoundedness() { return Boundedness.BOUNDED; }

        public SeaTunnelRowType getProducedType() {
            String[] names = new Selection(options).names;
            SeaTunnelDataType<?>[] types = new SeaTunnelDataType<?>[names.length];
            Arrays.fill(types, BasicType.STRING_TYPE);
            return new SeaTunnelRowType(names, types);
        }

        public List<CatalogTable> getProducedCatalogTables() {
            return Collections.singletonList(CatalogTableUtil.getCatalogTable(NAME, getProducedType()));
        }

        public AbstractSingleSplitReader<SeaTunnelRow> createReader(SingleSplitReaderContext context) {
            return new AbstractSingleSplitReader<SeaTunnelRow>() {
                private boolean done;
                public void open() {}
                public void close() {}
                public void internalPollNext(Collector<SeaTunnelRow> out) {
                    if (!done) {
                        List<String[]> rows;
                        try {
                            rows = new Selection(options).read();
                        } catch (Exception failure) {
                            // Never put driver diagnostics, business rows or connection properties into DS logs.
                            throw new IllegalStateException("DAB selection rejected: " + failure.getClass().getSimpleName());
                        }
                        for (String[] row : rows) out.collect(new SeaTunnelRow(row));
                        done = true;
                    }
                    context.signalNoMoreElement();
                }
            };
        }
    }
}
