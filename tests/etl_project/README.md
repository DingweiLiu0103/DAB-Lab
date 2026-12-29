# 双项目 SeaTunnel 订单回归

在一次性的 Linux Docker 引擎上从仓库根目录执行。构建阶段需要下载镜像和锁定的依赖。运行阶段使用内部网络，不发布端口。使用独立的项目名与临时卷，勿复用已有部署。两个海豚实例只在内部网络使用全新演示账号，测试完成即销毁。仅使用合成数据。

一次跑完交付与恢复，执行 `sh tests/etl_project/verify.sh`。脚本还会断言容器用户、特权状态、卷名称和读写模式。以下分步命令用于定位单项失败。

```sh
set -eu
docker build -t dataforge-web-tests:local .
docker build -t dataforge-trainer-tests:cpu -f Dockerfile.trainer .
docker build --target dolphin -t dataforge-phase-74-dolphin provision/etl-demo
docker build -t dataforge-selection:test provision/etl-selection
docker build -t dataforge-orders-check:test tests/etl_project
project=dab-orders-$(cat /proc/sys/kernel/random/uuid)
dc() { docker compose -p "$project" -f tests/etl_project/compose.yaml "$@"; }
trap 'dc down --volumes' EXIT
dc run --rm init
dc up -d --wait --wait-timeout 190 dsalpha dsbeta sales buyers
for worker in dsalpha dsbeta; do
  docker inspect --format '{{.Config.User}} {{.HostConfig.Privileged}} {{range .Mounts}}{{.Type}} {{.Destination}}:{{.RW}} {{end}}' "$(dc ps -q "$worker")"
  dc exec -T "$worker" sh -ec 'test ! -e /var/run/docker.sock && test ! -w /inputs && test -w /exchange'
done
dc exec -T dsalpha sh -ec 'test ! -w /run/dab-readers'
dc exec -T dsbeta sh -ec 'test ! -e /run/dab-readers && ! getent hosts sales && ! getent hosts dsalpha'
dc run --rm -T check
```

核对两端均为非特权 UID 10001、独立输出卷、只读输入卷。仅 alpha 有只读凭据卷和数据库网络。验证容器负责准备测试数据和检查结果，挂载了测试库引导凭据，不能作为应用或 Worker 使用。

默认验收两个只读库关联、项目 CSV、单库、数据库与项目 CSV、直接上传，以及从混合交付版本运行下游编排。双库用例会故意使一份 Worker 读凭据失效，预期出现一次失败并阻止登记，修复后显式重试。工作台的源预检和 Worker 都校验 PostgreSQL TLS。每条订单路径均检查原始内容、训练分组、两种 CPU 模型、独立测试、题集列权限、两次本地模拟回答和双库恢复。只跑一条可在 `check` 后加 `pair`、`file`、`single`、`hybrid`、`upload` 或 `pipeline`。

## 停机恢复演练

使用上面构建的镜像，重新创建独立项目。仅用于内置单机版 H2、合成订单和隔离网络。管理账号、旧节点票据及令牌限本次临时项目，不能复制到实际部署。使用来源和目标各自的元数据、交付卷。密钥卷与恢复目录分开，离线阶段无网络。

```sh
set -eu
project=dab-recovery-$(cat /proc/sys/kernel/random/uuid)
dc() { docker compose -p "$project" -f tests/etl_project/compose.yaml -f tests/etl_project/recovery.yaml "$@"; }
trap 'dc down --volumes' EXIT
dc run --rm -T init
dc up -d --wait dsbeta
dc run --rm -T check source
dc stop dsbeta
dc run --rm -T offline
dc up -d --wait restored
dc run --rm -T check verify
```

源端完成文件选源、登记、训练与建题，核对计划已下线，停止服务后才复制 H2 文件。目标端检查工作流版本、停用计划、唯一实例、交付与快照。还原后先验证失去来源授权的快照无法读取，再按原文件内容重新授权，最后检查旧节点失效、新节点可用。输出的还原秒数不含启动或人工核对。工作区、密钥和训练三卷另由 `DATAFORGE_TEST_RESTORE=1` 的 [Docker 浏览器回归](../docker_smoke.cjs)验证。

原生画布、计划、重启与停止由 [浏览器集成测试](../etl_smoke.cjs)单独覆盖。无需连接正式模型。
