# DataKit 单协议链路接收

轻量 Chart 使用 DataKit 2.22.0，在符合条件的 Linux 节点上各运行一个 Pod。**每次只选一行，再选原生 YAML 或 Helm。** 两种方式都使用 `datakit` 命名空间的 `datakit-service`、`datakit-conf` 和 `DaemonSet/datakit`。

| 链路协议 | 独立 YAML | Helm 参数 | 容器挂载文件 | 可选的注入规则 |
| --- | --- | --- | --- | --- |
| DDTrace（默认） | [9 号](../../yaml/9_datakit-daemonset.yaml) | [values-ddtrace.yaml](values-ddtrace.yaml) | `ddtrace.conf` | [7 号 Operator](../../yaml/7_datakit-operator-ddtrace-deployment.yaml) |
| OpenTelemetry | [12 号](../../yaml/12_datakit-opentelemetry-daemonset.yaml) | [values-opentelemetry.yaml](values-opentelemetry.yaml) | `opentelemetry.conf` | [8 号 Operator](../../yaml/8_datakit-operator-opentelemetry-deployment.yaml) |

**从旧双协议版本迁移前先核对上游。** 原 9 号路径和 Chart 默认值现已改为只启用 DDTrace。仍在发送 OTLP 的业务需要使用对应的接收端。既有 [按标签选择探针的 Operator 示例](examples/datakit-operator-dual.yaml) 只负责注入，不会让单协议 DataKit 同时支持两种探针。不要把两种协议的业务都指向同一个单协议服务。切换时安排维护窗口，等新接收端就绪，再更新注入规则和需要重新注入的业务 Pod。

轻量版不采集主机、容器、日志或 StatsD，不使用特权、宿主机网络、宿主机目录或集群读取权限。临时缓存随 Pod 重建而丢失。需要主机指标、Java JMX 的 StatsD 或集中式 Deployment 时，参见[官方方案](../datakit-official/README.md)。

## 配置

- 在私有副本中替换完整 `ENV_DATAWAY`，使用普通 DataWay 和业务工作空间的写入 Token。Helm 通过 `datakit.dataway_url` 设置相同的环境变量。无需单独创建 Secret。能查看工作负载或 Helm 发布记录的人可能读到该值，勿将真实凭据提交到仓库。
- 原生清单的 `ConfigMap/datakit-conf` 与 Helm 的 `dkconfig` 都按文件存放 TOML。通过 `subPath` 只读挂载到 `/usr/local/datakit/conf.d/<采集器名>.conf`。容器保留同名的 `ENV_DEFAULT_ENABLED_INPUTS`，具体参数全部写在文件中。无需再设置 `ENV_INPUT_OTEL_*`。
- [DDTrace](https://docs.guance.com/integrations/ddtrace/) 的探针上报到 `datakit-service.datakit.svc.cluster.local:9529`，支持 `/v0.3/traces`、`/v0.4/traces` 和 `/v0.5/traces`。
- [OpenTelemetry](https://docs.guance.com/integrations/opentelemetry/) 的 OTLP/HTTP 基础地址是 `http://datakit-service.datakit.svc.cluster.local:9529/otel`，Trace 路径为 `/otel/v1/traces`。OTLP/gRPC 使用 TCP 4317。集群域名不同需相应调整探针地址。

## 安装与更新

以下示例使用 DDTrace。选择 OpenTelemetry 时将文件替换为上表同一行的版本。原生方式先创建命名空间（已有则跳过），再应用已填写下游地址的私有副本。

```sh
kubectl create namespace datakit
kubectl apply -f /secure/9_datakit-daemonset.yaml
kubectl -n datakit rollout status daemonset/datakit --timeout=10m
```

单独修改 ConfigMap 内容后，现有 Pod 的 `subPath` 不会自动刷新。此时执行 `kubectl -n datakit rollout restart daemonset/datakit`，并再次检查滚动状态。使用本 Chart 升级时，Pod 模板上的配置摘要会随配置变化自动更新。

Helm 方式在私有文件 `/secure/datakit.yaml` 设置下游地址，并保留需要的镜像、资源等自定义参数。

```yaml
datakit:
  dataway_url: "http://dataway.utils.svc.cluster.local:9528?token=CHANGE_ME_WORKSPACE_TOKEN"
```

```sh
values=charts/datakit/values-ddtrace.yaml
helm lint --strict charts/datakit -f "$values" -f /secure/datakit.yaml
helm upgrade --install datakit charts/datakit -n datakit --create-namespace \
  --reset-values -f "$values" -f /secure/datakit.yaml --wait --timeout 10m
```

升级前备份原发布配置。`--reset-values` 会清除旧自定义值，需在私有文件中显式补回。删除旧 `datakit.default_enabled_inputs`、`datakit.otel_http`、`datakit.otel_grpc` 三个参数。轻量 Chart 根据唯一的 `dkconfig` 文件推导采集器和端口，并校验 TOML 表名与文件名是否一致。

## 验收

```sh
kubectl -n datakit get ds,svc,pod,endpointslices -o wide
kubectl -n datakit get configmap datakit-conf -o go-template='{{range $key, $value := .data}}{{println $key}}{{end}}'
```

检查新 Pod 的挂载文件、DataKit 启动日志和接收服务的后端。按[Operator 说明](../datakit-operator/README.zh-CN.md)核对注入的探针和地址。选用对应协议的业务发送请求，对比 DataKit 的 `datakit_http_api_total` 或 `datakit_io_feed_point_sum` 增量，并在目标工作空间按 Trace ID 查找。使用空传输或占位地址时无法验证入库。
