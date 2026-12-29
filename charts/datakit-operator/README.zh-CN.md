# DataKit Operator 链路探针部署

这里提供两种独立的安装配置。**每个集群选择一个协议，再选择 YAML 或 Helm 其中一种方式。** 两种配置共用 `datakit-operator` 和集群级的 `datakit-operator-mutation` Webhook。不要批量执行 `kubectl apply -f yaml/`，也不要把两个 values 一起传给 Helm。这样会覆盖前一份注入规则。

| 方案 | 独立 YAML | Helm 参数 | DataKit 采集器 |
| --- | --- | --- | --- |
| DDTrace | [7_datakit-operator-ddtrace-deployment.yaml](../../yaml/7_datakit-operator-ddtrace-deployment.yaml) | [values-ddtrace.yaml](values-ddtrace.yaml) | `ddtrace`，如需 Java JMX 指标另启 `statsd` |
| OpenTelemetry | [8_datakit-operator-opentelemetry-deployment.yaml](../../yaml/8_datakit-operator-opentelemetry-deployment.yaml) | [values-opentelemetry.yaml](values-opentelemetry.yaml) | `opentelemetry` |

## 安装前

1. 按[官方安装说明](https://docs.guance.com/datakit/datakit-operator/#install)确认集群启用 MutatingAdmissionWebhook，建议 Kubernetes 1.24 及以上、Helm 3。清单包含集群级 RBAC 和 Pod 创建 Webhook，需具有相应安装权限。保留 `datakit` 命名空间及 `datakit-operator` Service 名，证书匹配 `datakit-operator.datakit.svc`。
2. Operator 负责注入。链路接收端是已有 DataKit。检查 `datakit-service.datakit.svc.cluster.local` 的 TCP 9529、业务 Pod 到 Service 的网络连通性及所选采集器。集群 DNS 后缀、服务名称或监听端口不同时，修改所选文件中的对应地址。Operator 的 HTTPS 443 映射到 9543，DataWay 的 9528 是网关入口。
3. 已有 Operator 时先导出现有 `jsonconfig` 和 Helm 自定义配置，再合并业务规则。两个示例都单独设置完整的 `configmap.jsonconfig`，默认不启用 Beacon、另一种协议、logfwd、Flameshot 或日志改写。不要让有效的旧版 `admission_inject` 覆盖 v2 规则。
4. 离线时预先同步 Operator 镜像和所需语言的 init 镜像。两套配置都使用 `IfNotPresent`。OpenTelemetry 探针来自 GHCR，需要确认目标节点能访问或替换为已同步的内部镜像地址。

```bash
kubectl get mutatingwebhookconfiguration datakit-operator-mutation --ignore-not-found
kubectl -n datakit get svc datakit-service
kubectl -n datakit get endpointslice -l kubernetes.io/service-name=datakit-service
```

## 安装

以下命令从本仓库根目录运行。原生清单和 values 各选择对应的一份。

### 原生 YAML

命名空间不存在时先运行 `kubectl create namespace datakit`。以下默认选 DDTrace，如需 OpenTelemetry，将 FILE 改成注释中的路径。

```bash
FILE=yaml/7_datakit-operator-ddtrace-deployment.yaml
# FILE=yaml/8_datakit-operator-opentelemetry-deployment.yaml
kubectl apply -f "$FILE"
kubectl -n datakit rollout status deployment/datakit-operator --timeout=2m
```

修改 ConfigMap 里的规则后，执行 `kubectl -n datakit rollout restart deployment/datakit-operator` 并等待就绪。手工改变 ConfigMap 不会更新已运行进程的 `ENV_JSON_CONFIG`。

### Helm

```bash
VALUES=charts/datakit-operator/values-ddtrace.yaml
# VALUES=charts/datakit-operator/values-opentelemetry.yaml
helm lint --strict ./charts/datakit-operator -f "$VALUES"
helm upgrade --install datakit-operator ./charts/datakit-operator \
  -n datakit --create-namespace --reset-values -f "$VALUES" --wait --timeout 3m
```

使用本地 Chart 时要指定其中一份 values。只用上游默认 `values.yaml` 会启用 Java Beacon 示例。Helm 模板使用 ConfigMap 校验和触发更新。`--reset-values` 会重置原有自定义值，升级前需将保留项合并到所选 values。切换协议时沿用同一 release。原生 YAML 与 Helm Deployment 的 selector 不同，不可直接覆盖切换安装方式。

上游 NOTES 的端口转发示例显示 HTTP，实际服务为 HTTPS。可用下列命令检查 `/v1/ping`，再单独验证注入。第一条命令保持运行，其余命令在另一终端执行。

```bash
kubectl -n datakit port-forward svc/datakit-operator 19543:443
```

```bash
ca_file="$(mktemp)"
kubectl get mutatingwebhookconfiguration datakit-operator-mutation \
  -o jsonpath='{.webhooks[0].clientConfig.caBundle}' | openssl base64 -d -A > "$ca_file"
curl --noproxy '*' --cacert "$ca_file" --resolve datakit-operator.datakit.svc:19543:127.0.0.1 \
  -fsS https://datakit-operator.datakit.svc:19543/v1/ping
rm -f "$ca_file"
```

## 业务 Pod 如何选择探针

在工作负载的 `spec.template.metadata.labels` 下保留原有标签，设置非空 `app` 服务名和匹配安装方案的 `admission.datakit/trace`。两个标签必须在同一个 Pod 上。规则没有限定业务命名空间，因此在各命名空间中都只对明确选择该配置的 Pod 生效。不要给 Operator 自己加注入标签。如果同一集群需要同时支持多个协议，应在同一份 jsonconfig 中合并 otels、ddtraces 规则。单个 Pod 仍然只匹配其中一种。

```yaml
spec:
  template:
    metadata:
      labels:
        app: orders
        admission.datakit/trace: ddtrace-java
```

| 业务运行时 | DDTrace 标签值 | OpenTelemetry 标签值 |
| --- | --- | --- |
| Java | `ddtrace-java` | `otel-java`，Java 8+ |
| Python | `ddtrace-python`，3.9–3.14 | `otel-python`，3.10–3.14，glibc Linux |
| Node.js | `ddtrace-nodejs`，18–25 | `otel-nodejs`，22.15+，CommonJS |
| PHP，glibc | `ddtrace-php-gnu` | 不提供 |
| PHP，musl | `ddtrace-php-musl` | 不提供 |

- 本仓库的选择标签由 `label_selectors` 定义。`check_annotation: false` 表示按标签使用规则中指定的镜像，无需再填版本注解。需要其他语言版本时，请对照 [DDTrace](https://docs.guance.com/datakit/operator-ddtrace/) 或 [OpenTelemetry](https://docs.guance.com/datakit/operator-otel/) 的运行时兼容表。
- 7 号、DDTrace values 和按标签合并的示例默认关闭 DDTrace 探针的远程配置轮询，避免对 DataKit 反复请求 `/v0.7/config`。Java、Python、Node.js 注入 `DD_REMOTE_CONFIGURATION_ENABLED=false`，PHP GNU 与 musl 注入 `DD_REMOTE_CONFIG_ENABLED=false`。更新 Operator 后，已运行的业务 Pod 需重新创建才会采用新变量。
- DDTrace 通过 `DD_AGENT_HOST` 和 `DD_TRACE_AGENT_PORT=9529` 上报。Java JMX 另使用 UDP 8125。OTel 使用 `http/protobuf`，基础地址 `http://datakit-service.datakit.svc.cluster.local:9529/otel`，探针追加 `/v1/traces`。示例只开启 Trace 导出。
- `DD_SERVICE` 或 `OTEL_SERVICE_NAME` 从 `metadata.labels['app']` 读取。业务容器已有同名环境变量时通常保留原值。Operator 不自动识别运行时，Pod 内多个普通容器都会受到注入影响。
- 在 Pod 模板的 **annotations** 中设置 `admission.datakit/tracing.enabled: "false"` 可停用链路注入。只停用某种探针时使用 `admission.datakit/ddtrace.enabled` 或 `admission.datakit/otel.enabled`。使用 `admission.datakit/enabled: "false"` 可停用该 Operator 的全部 Pod 变更。

## 验收与排查

Operator 就绪后，使用对应标签进行服务端 dry-run。下列命令不创建业务 Pod，也不拉取应用镜像。

```bash
TRACE=ddtrace-java
# TRACE=otel-java
kubectl -n default run trace-demo --image=eclipse-temurin:17-jre \
  --labels="app=orders,admission.datakit/trace=$TRACE" \
  --dry-run=server -o jsonpath='{.spec.initContainers[*].name}{"\n"}'
```

DDTrace 应出现 `datakit-lib-init`，OpenTelemetry 应出现 `datakit-otel-lib-init`。未匹配的 Pod 不应出现相应 init 容器。Webhook 使用 `failurePolicy: Ignore`，即使业务 Pod 创建成功也要检查实际的注入结果。

注入仅发生在 Pod 创建时。调整选择条件后，按业务变更流程重建目标 Pod。确认 init 容器成功、启动参数与服务名正确，再向应用发送实际请求并在 APM 按 `app` 对应服务名查询链路。检查 [DataKit DDTrace 采集器](https://docs.guance.com/integrations/ddtrace/) 或 [DataKit OpenTelemetry 采集器](https://docs.guance.com/integrations/opentelemetry/) 的日志和上报状态。上游 Chart 自带的 test hook 只执行 wget，不能代替注入验收。

## 上游版本

- 为兼容 Helm 4 严格校验，仓库中的 Chart 版本号使用 `1.10.5`。默认镜像标签和 `appVersion` 仍为 `v1.10.5`。
- 两份原生文件以 [官方 YAML](https://static.guance.com/datakit-operator/datakit-operator.yaml) v1.10.5 为基础，保留配套 Webhook、CA、Service 和 RBAC，调整探针规则、镜像拉取策略和用于区分两套部署的 Pod 模板注解。
- 本目录以[官方 Helm v1.10.5](https://pubrepo.guance.com/chartrepo/datakit-operator/charts/datakit-operator-v1.10.5.tgz) 为基础，包含对应原始模板及两份附加 values。[发布索引](https://pubrepo.guance.com/chartrepo/datakit-operator/index.yaml) 的官方压缩包 SHA-256 为 `c8d607a732523e26e5bef5cfeef8917759fcc893ea7523d0670f809bb15bea61`。此值只对应下载的上游包。
