# DataKit 双协议链路接收

本目录是仓库维护的链路接收专用 Chart，应用为 DataKit 2.22.0。[独立 YAML](../../yaml/9_datakit-daemonset.yaml) 与本目录的默认配置提供相同的 Service、采集器及端口。二选一安装，命名空间统一为 `datakit`。每个符合条件的 Linux 节点上运行一个 Pod。

- 参考 [DataKit 2.x 官方 YAML](https://static.guance.com/datakit-v2/datakit.yaml) 与[官方 Helm 配置](https://docs.guance.com/datakit/datakit-helm/)。另保留 [2.21.0 官方原包](../datakit-2.21.0.tgz) 供对照，其默认采集范围、宿主机权限和配置不同。不要把两份 Chart 同时安装。官方包 SHA-256 为 `b9b3b345c63fe026db1170b035a0dd54184c2ae4666333c13eb4d86ba4927523`。
- 默认明确开启 `ddtrace,opentelemetry`，未启用整机、容器、日志和 StatsD 采集。这里不需要特权模式、hostNetwork、宿主机目录挂载或读取集群资源的角色。Pod 的临时缓存会随 Pod 重建消失。Java JMX 使用的 StatsD UDP 8125 不在本配置范围内。
- [DDTrace](https://docs.guance.com/integrations/ddtrace/) 使用 `datakit-service.datakit.svc.cluster.local:9529`。本次实测 Node.js 上报为 `PUT /v0.4/traces`。
- [OpenTelemetry](https://docs.guance.com/integrations/opentelemetry/) 默认探针使用 HTTP/protobuf，基础地址 `http://datakit-service.datakit.svc.cluster.local:9529/otel`，实际 Trace 路径为 `/otel/v1/traces`。另启用 OTLP/gRPC 4317。仅提供 ClusterIP，请根据工作负载限制来源网络。
- `ENV_DATAWAY` 是完整下游 URL，使用普通 DataWay 和目标工作空间的写入 Token。示例使用 `dataway.utils.svc.cluster.local:9528`。不要使用 RUM 专用入口、RUM Client Token 或网关管理凭据。集群域名不是 cluster.local 时请一并调整 Operator 的接收地址。

## 方式一：原生 YAML

新环境先创建命名空间。将 9 号文件复制到受保护的本地目录，替换 `stringData.ENV_DATAWAY` 的完整 URL。不要将填好真实凭据的文件提交到代码仓库。以下命令从仓库根目录执行，假设本地副本为 `/secure/datakit.yaml`。

```bash
kubectl create namespace datakit
kubectl create -f /secure/datakit.yaml
kubectl -n datakit rollout status daemonset/datakit --timeout=10m
```

已有 Secret 的环境更新工作负载时，跳过凭据。

```bash
kubectl apply -f yaml/9_datakit-daemonset.yaml -l 'app.kubernetes.io/component!=credentials'
```

**待配置环境切换正式 DataWay**：把 `/secure/datakit.yaml` 中的完整地址换成已注册可达的普通网关地址和目标工作空间 Token，确认不含 `null-transport`、测试地址和占位符。只更新 Secret 后滚动重启 DataKit，Operator 和业务 Pod 无需因该项配置重启。

```bash
kubectl apply -f /secure/datakit.yaml -l 'app.kubernetes.io/component=credentials'
kubectl -n datakit rollout restart daemonset/datakit
kubectl -n datakit rollout status daemonset/datakit --timeout=10m
```

若测试环境配置了本地空传输，切换前的 Trace 不会入库，也不会事后补发。切换后用新的业务请求验证目标 APM。

## 方式二：本目录 Helm Chart

在本地私有 values 文件中填写 `datakit.dataway_url`。也可设置 `datakit.dataway_secret_create: false` 引用预先配置的 Secret，使用 `datakit.dataway_secret_name`、`datakit.dataway_secret_key` 指定名称和键。使用外部 Secret 时更新后需重启 DaemonSet。

```bash
helm lint --strict ./charts/datakit -f /secure/datakit-values.yaml
helm upgrade --install datakit ./charts/datakit -n datakit --create-namespace \
  -f /secure/datakit-values.yaml --wait --timeout 10m
```

## 可选：同一集群按标签选择两种探针

[双协议 Operator 示例](examples/datakit-operator-dual.yaml) 合并 7、8 号文件的探针规则，仅用于链路自动注入，不会随本 Chart 自动安装。需要独立安装一次。**不要再叠加 7、8 号清单或安装另一个同名 Operator。** 已有 Operator 时先导出配置并评估规则合并，不要直接覆盖。这个示例只给专用服务账号授予 datakit 内 Lease 的只读权限，不开放 Cluster API、日志配置查询或选举写入能力。

```bash
kubectl apply -f charts/datakit/examples/datakit-operator-dual.yaml
kubectl -n datakit rollout status deployment/datakit-operator --timeout=3m
```

在业务工作负载的 `spec.template.metadata.labels` 同时配置非空 `app` 服务名和一种探针标签，例如：

```yaml
spec:
  template:
    metadata:
      labels:
        app: orders
        admission.datakit/trace: ddtrace-nodejs
```

| 运行时 | DDTrace | OpenTelemetry |
| --- | --- | --- |
| Java | ddtrace-java | otel-java |
| Node.js | ddtrace-nodejs | otel-nodejs |
| Python | ddtrace-python | otel-python |
| PHP | ddtrace-php-gnu 或 ddtrace-php-musl | 不支持 |

完整兼容范围见 [Operator 中文说明](../datakit-operator/README.zh-CN.md)。一个 Pod 选一个协议。示例排除 kube-system、kube-node-lease、kube-public、ingress-nginx 和 datakit。业务 Pod 需要重建才会触发注入，节点必须能拉取对应的 init 镜像。若 GHCR 无法直连，请预导入同一镜像或修改相应规则到受信的镜像仓库。不得将包含不同语言的多容器 Pod 当成独立注入目标，需核对所有容器的启动环境。

## 验收

```bash
kubectl -n datakit get ds,deploy,svc,pod,endpointslices -o wide
for trace in ddtrace-nodejs otel-nodejs none; do
  kubectl -n default run check-inject --image=node:22-alpine \
    --labels="app=orders,admission.datakit/trace=$trace" \
    --dry-run=server -o jsonpath='{.spec.initContainers[*].name}{"\n"}'
done
```

期望依次出现 `datakit-lib-init`、`datakit-otel-lib-init` 和空行。随后检查新建业务 Pod 的 init 容器退出码和探针启动参数，发送真实请求。用 Pod 的 `/metrics` 检查 `datakit_http_api_total`、`datakit_io_feed_point_sum` 的增量。检查节点时应逐个 Pod 查看，Service 会分发请求。最后按服务名和 Trace ID 在目标工作空间确认入库。
