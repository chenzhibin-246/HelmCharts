# 观测云 Launcher

此 Chart 安装用于部署、升级观测云的 Launcher Web 服务。完成安装后，管理员还需在 Launcher 中选择要部署的产品和组件。安装本 Chart 不会自动安装整套观测云。

基于[官方 Launcher Chart 1.148.246](https://pubrepo.guance.com/chartrepo/launcher/charts/launcher-1.148.246.tgz) 调整。镜像版本为 `launcher-39df8eb-1798552352`。上游包的 SHA-256 记录在 [Chart.yaml](Chart.yaml) 中。参见[观测云安装文档](https://docs.guance.com/deployment/launcher-install/)。

## 一个文件设置入口和密码

[values.yaml](values.yaml) 的前三段依次为 `service`、`ingress` 和 `auth`。可以在一个本地副本中修改这三段，再用一次 `-f` 传入完整参数。

| 配置 | 默认值 | 说明 |
| --- | --- | --- |
| `service.type`、`service.nodePort` | `NodePort`、`30001` | 节点的 30001 端口转发到 Service 的 5000 端口 |
| `ingress.enabled`、`ingress.className` | `true`、`nginx` | Ingress 将根路径转发到同一 Service 的 5000 端口 |
| `ingress.hostName` | `launcher-127.test` | 示例域名，替换为实际管理域名，并配置内网 DNS 或操作机 hosts |
| `auth.password` | 见 values.yaml 的公开测试密码 | 新安装时可直接修改引号中的密码。也可改用哈希或已有 Secret |

**默认密码是公开信息，仅用于隔离验证。** 安装前请设置独立密码或引用已有 Secret。NodePort 可以绕过 Ingress 的 TLS 和 Basic Auth，管理员应限制两个入口的访问来源。如仅使用本机端口转发，请把 `service.type` 改为 `ClusterIP` 并把 `ingress.enabled` 改为 `false`。

下例使用独立认证 Secret。可以在同一个文件中保留原有的镜像、存储和调度配置。仅在本机手填密码时，将 `auth.existingSecret` 和 `auth.passwordHash` 清空，再填写 `auth.password`。请勿把实际运维密码提交到 Git。

```yaml
service:
  type: NodePort
  port: 5000
  nodePort: 30001

ingress:
  enabled: true
  className: nginx
  hostName: "launcher-127.test"
  tls: ""

auth:
  existingSecret: "launcher-credentials"
  passwordHash: ""
  password: ""
  secretKey: ""
```

## 安装前

- 使用 Kubernetes 1.23+ 和 Helm 3 或 4。下文命令从仓库根目录执行，Release 和命名空间均使用 `launcher`。同一命名空间只安装一份。
- **权限**　默认将专用服务账号 `launcher` 绑定到 `cluster-admin`，使安装器可以跨命名空间管理集群。只应在受信任的集群中启用，并限制能创建该命名空间工作负载的人员。若已有专用账号及授权，可同时设置 `serviceAccount.create=false`、`serviceAccount.name=<账号>` 和 `rbac.create=false`。
- **访问**　默认同时启用 NodePort 和 Ingress。请先确认节点端口未占用，集群已安装对应的 Ingress Controller，且域名和路由没有冲突。
- **存储**　默认从 `nfs-client` 申请 5 GiB 的 ReadWriteMany 卷。运行 `kubectl get storageclass` 核实存储类。若没有动态存储类，按下方本地卷示例操作。

## 安装或升级

在本地准备 `launcher.local.yaml`，配置认证、入口和存储。可以从上面的示例开始，也可以复制 [values.yaml](values.yaml) 后修改。引用已有 Secret 时，请先按下文创建该 Secret。

```bash
helm lint --strict ./charts/launcher -n launcher -f ./launcher.local.yaml
helm upgrade --install launcher ./charts/launcher -n launcher --create-namespace \
  -f ./launcher.local.yaml --wait --timeout 10m
kubectl -n launcher get deployment,pod,service,ingress,pvc
helm test launcher -n launcher --logs --timeout 3m
kubectl -n launcher delete pod launcher-test-connection --ignore-not-found
```

在可连接 Kubernetes API 的操作机上建立本地转发，然后打开 <http://127.0.0.1:15000/>。关闭终端或按 Ctrl+C 即可停止转发。

```bash
kubectl -n launcher port-forward svc/launcher 15000:5000
```

首次安装时，如需自动生成随机密码，将 `auth.existingSecret`、`auth.passwordHash` 和 `auth.password` 都设为 `""`。仅在可信终端上读取 Chart 生成的密码。

```bash
kubectl -n launcher get secret launcher-auth -o jsonpath='{.data.LAUNCHER_AUTH_PASSWORD}' | base64 -d
printf '\n'
```

**升级时保留原有认证和存储参数。** 使用已有 Secret 或哈希时，Helm 合并进来的公开密码默认值不会覆盖它们。自定义明文密码、哈希及已有 Secret 仍需三选一。联机升级会复用已生成的登录密码及会话密钥。若原实例使用已有 Secret 或哈希，遗漏这些参数且仅剩公开默认密码时，升级会中止。可先通过 `helm upgrade --dry-run=server --hide-secret` 核实。离线模板渲染无法读取集群里的 Secret。

## 单节点本地卷

适合没有 StorageClass 的验证环境。卷固定在一个节点，节点故障时数据不会自动迁移。PV 标注的容量不会自动为本地目录设置文件系统配额。

1. 在目标节点上确认磁盘空间，创建独立的空目录。官方镜像默认以 root 身份运行。

   ```bash
   sudo install -d -m 0700 /var/lib/k8s-local-pv/launcher-persistent-data
   ```

2. 在操作机上运行 `kubectl get nodes -L kubernetes.io/hostname`，复制 [local-pv.yaml](examples/local-pv.yaml) 到本地，将 `worker-01` 替换为目标节点的实际标签。确认 PV 名称、目录和预绑定的 PVC 与其他应用不冲突。
3. 将 [本地存储示例](examples/values-local.yaml) 的 `storageClassName` 和 `persistence` 两段合并到上面的 `launcher.local.yaml`，保留认证与入口配置。以下命令中的 `local-pv.yaml` 指修改后的独立 PV 定义。PVC 由 Helm 创建。

   ```bash
   kubectl create namespace launcher --dry-run=client -o yaml | kubectl apply -f -
   kubectl create -f local-pv.yaml
   helm upgrade --install launcher ./charts/launcher -n launcher \
     -f ./launcher.local.yaml --wait --timeout 10m
   kubectl -n launcher get pvc persistent-data -o wide
   helm test launcher -n launcher --logs --timeout 3m
   kubectl -n launcher delete pod launcher-test-connection --ignore-not-found
   ```

已有 PVC 时，单独设置 `persistence.existingClaim=<PVC 名称>`，无需再创建 PV 或传入本地卷示例。升级时保留原存储、认证和镜像参数，避免修改已绑定 PVC 的不可变字段。

`helm test` 通过不挂载服务账号令牌的短期 Pod 访问 Service，检查 HTTP 200 和同一服务上的密码登录表单。测试完成后保留 Pod 以便读取日志，可按上面的命令清理，下次运行也会自动替换旧测试 Pod。登录和持久化需另行验证。

## 使用已有凭据

生产环境建议预先在 `launcher` 命名空间创建 Opaque Secret，并通过 `auth.existingSecret` 引用。Secret 必须包含以下两个键。

| 键 | 内容 |
| --- | --- |
| `LAUNCHER_AUTH_PASSWORD_HASH` | Launcher 兼容的 Werkzeug 密码哈希，例如用 `generate_password_hash` 生成 |
| `LAUNCHER_SECRET_KEY` | 独立生成的高强度随机会话密钥 |

例如，在准备好两份受保护的文件后执行以下命令。文件内容不应带换行符。请勿将凭据、渲染出的 Secret 或真实环境参数提交到 Git。

```bash
kubectl create namespace launcher --dry-run=client -o yaml | kubectl apply -f -
kubectl -n launcher create secret generic launcher-credentials \
  --from-file=LAUNCHER_AUTH_PASSWORD_HASH=/secure/launcher-password-hash \
  --from-file=LAUNCHER_SECRET_KEY=/secure/launcher-session-key
helm upgrade --install launcher ./charts/launcher -n launcher \
  --set-string auth.existingSecret=launcher-credentials \
  --set-string storageClassName=nfs-client --wait --timeout 10m
```

如需更新外部 Secret，请按凭据管理流程更新后重启 Launcher Deployment，使环境变量生效。使用 GitOps 或离线 `helm template` 时也建议引用已有 Secret，避免每次渲染生成不同的随机值。内联的 `auth.passwordHash`、`auth.password`、`auth.secretKey` 及镜像仓库凭据会进入 Helm 发布记录，勿在公开文件中填写。

## 参数与排查

| 参数 | 默认值 | 用途 |
| --- | --- | --- |
| `image.repository`、`image.tag`、`image.digest` | 官方仓库、Chart 应用版本、空 | 可指定私有镜像及 sha256 摘要 |
| `image.pullPolicy` | `IfNotPresent` | 主容器和测试容器使用同一镜像，离线环境请提前在可调度节点导入 |
| `imageSecrets.existingSecret` | 空 | 引用已有 dockerconfigjson Secret。公开镜像无需空凭据 |
| `service.type`、`service.port` | `NodePort`、`5000` | 节点端口默认 30001，容器监听 5000 |
| `ingress.enabled`、`ingress.hostName` | `true`、`launcher-127.test` | 修改为实际内网域名。TLS 使用 `ingress.tls` 引用证书 Secret |
| `ingress.basicAuth.enabled` | `false` | 开启后需配置 `ingress.basicAuth.secretName`，供 NGINX Ingress 使用 |
| `storageClassName` | `nfs-client` | YAML 的 null 采用集群默认类，空字符串或上游约定的 `default` 匹配无类 PV |
| `persistence.retain` | `true` | 给 Chart 创建的 PVC 增加 Helm 保留策略 |
| `resources`、`nodeSelector`、`tolerations`、`affinity` | 见 [values.yaml](values.yaml) | 调整资源与节点调度 |

若 Pod 一直 Pending，先检查 `kubectl -n launcher describe pvc persistent-data`、PV 节点亲和性和节点目录。若镜像拉取失败，检查仓库访问与 `imageSecrets`。若页面未就绪，检查以下信息。

```bash
kubectl -n launcher get events --sort-by=.metadata.creationTimestamp
kubectl -n launcher logs deploy/launcher --tail=100
kubectl -n launcher get endpointslice -l kubernetes.io/service-name=launcher
kubectl auth can-i create namespaces --as=system:serviceaccount:launcher:launcher
```

常规升级使用 `helm upgrade`。确需卸载时先备份数据和凭据，再执行 `helm uninstall launcher -n launcher`。默认保留 PVC，独立创建的 PV 及外部 Secret 仍在。重新安装时先确认这些对象的归属，再通过 `persistence.existingClaim` 和 `auth.existingSecret` 复用。
