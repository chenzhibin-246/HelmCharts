# Launcher



## 快速安装

```shell
$ helm repo add launcher https://pubrepo.guance.com/chartrepo/launcher
$ helm install my-launcher launcher/launcher -n launcher --create-namespace  \
  --set ingress.hostName="launcher.my.com",storageClassName=nfs-client
```

## 介绍

此图表使用 [Helm](https://helm.sh) package manager 在[Kubernetes](http://kubernetes.io)集群上引导 [Launcher](https://guance.com/) 部署。


## 先决条件

- Kubernetes 1.12+
- Helm 3.0-beta3+
- PV provisioner support in the underlying infrastructure
- ReadWriteMany volumes for deployment scaling

## 安装图表

要安装版本名为`my release`的图表，请执行以下操作：:
```shell
$ helm repo add launcher https://pubrepo.guance.com/chartrepo/launcher
$ helm install my-launcher launcher/launcher -n launcher --create-namespace  \
  --set ingress.hostName="launcher.my.com",storageClassName=nfs-client
```

该命令以默认配置在Kubernetes集群上部署Launcher。[参数](#parameters)部分列出了安装期间可以配置的参数。

> **Tip**: 使用列出所有版本 `helm list -n launcher`

## Launcher 访问认证

Launcher 强制启用登录认证。未显式配置密码时，首次打开 Launcher 页面会进入认证初始化页面，要求使用人设置管理员密码后才能继续使用。

推荐使用密码 Hash：

```shell
python -c "from werkzeug.security import generate_password_hash; print(generate_password_hash('your-password'))"
```

安装时配置 Hash：

```shell
helm install my-launcher launcher/launcher -n launcher --create-namespace \
  --set ingress.hostName="launcher.my.com",storageClassName=nfs-client \
  --set auth.passwordHash='生成的 hash'
```

也可以直接在 launcher workload 中配置 `LAUNCHER_SECRET_KEY`，以及可选的 `LAUNCHER_AUTH_PASSWORD_HASH` 或 `LAUNCHER_AUTH_PASSWORD`。如果未配置密码，首次访问页面会要求设置密码，并自动写入 launcher workload 的环境变量。

如果忘记页面上设置的密码，可以在 launcher workload 中手工设置 `LAUNCHER_AUTH_PASSWORD` 或 `LAUNCHER_AUTH_PASSWORD_HASH`，并确保存在 `LAUNCHER_SECRET_KEY`，然后重启 launcher Pod。

## 卸载图表

要卸载或删除 `my-launcher` 部署：

```console
$ helm delete my-launcher -n launcher
```

该命令将删除与图表关联的所有 Kubernetes 组件，并删除版本。

## 参数

下表列出了启动器图表的可配置参数及其默认值。

| Parameter             | Description                           | Default           |
| --------------------- | ------------------------------------- | ----------------- |
| `storageClassName `   | PVC Storage Class                     | `nfs-client`      |
| `persistence.size`    | PVC Storage Request                   | `8Gi`             |
| `image.repository`    | Launcher image name                   | `nil`             |
| `image.tag`           | Launcher image tag                    | `nil`             |
| `image.pullPolicy`    | Image pull policy                     | `IfNotPresent`    |
| `service.type`        | Kubernetes Service type               | `ClusterIP`       |
| `service.port`        | Service HTTP port                     | `5000`            |
| `auth.passwordHash`   | Werkzeug password hash                | `nil`             |
| `auth.password`       | Plain password, passwordHash preferred | `nil`            |
| `auth.secretKey`      | Flask session secret key              | `nil`             |
| `ingress.enabled`     | Enable ingress controller resource    | `false`           |
| `ingress.hostName`    | Default host for the ingress resource | `launcher.my.com` |
| `ingress.annotations` | Ingress annotations                   | `{}`              |
| `ingress.basicAuth.enabled` | Enable nginx ingress basic auth | `false`           |
| `ingress.basicAuth.secretName` | Existing htpasswd Secret name | `nil`        |
| `ingress.tls`         | TLS Secret (certificates)             | `nil`             |
| `imageSecrets.url`    |   registry-key url           | `pubrepo.guance.com`             |
| `imageSecrets.username` | registry-key username              | `""`              |
| `imageSecrets.password` | registry-key password            | `""`              |

镜像仓库默认使用空用户名和空密码。仓库需要认证时，将凭证写入权限为 `600` 且不纳入版本控制的 `registry-auth-values.yaml`：

```yaml
imageSecrets:
  username: "<username>"
  password: "<password>"
```

```shell
chmod 600 registry-auth-values.yaml
helm install my-launcher launcher/launcher -n launcher --create-namespace \
  -f registry-auth-values.yaml \
  --set ingress.hostName="launcher.my.com",storageClassName=nfs-client
```



使用--set key=value[,key=value]参数指定每个参数以进行 Helm 安装。例如

```console
$ helm install my-launcher dataflux/launcher -n launcher --create-namespace  \
  --set ingress.hostName="launcher.my.com",storageClassName=nfs-client
```

或者，可以在安装图表时提供指定上述参数值的YAML文件。例如

```console
$ helm install my-release -f values.yaml <helm-repo>/Launcher
```

> **Tip**: 可以使用默认值[values.yaml](values.yaml)
