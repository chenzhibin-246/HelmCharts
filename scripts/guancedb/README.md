# 初始化 GuanceDB 和 ScopeDB 的元数据库

这两份 YAML 可以单独部署。镜像首次初始化空数据目录时，依次创建原有业务库和元数据库。已有 PVC 的实例请直接看[在线补齐](#在线补齐)，保留原来的 Secret、数据库和 PVC。

| 清单与集群内地址 | 保留的库和用户 | 新库和用户 | 新增的独立 Secret |
| --- | --- | --- | --- |
| [MySQL](../../yaml/0_mysql-statefulset.yaml) · `mysql.middleware:3306` | `FT2.0` / `admin` | `guance_meta` / `guance_meta` | `guancedb-mysql-auth` 中的 `metadataMySQLUsername` 和 `metadataMySQLPassword` |
| [PostgreSQL](../../yaml/2_postgresql-statefulset.yaml) · `postgresql.middleware:5432` | `app` / `app` | `scopedb_meta` / `scopedb` | `scopedb-postgresql-auth` 中的 `SCOPEDB_DB_PASSWORD` |

[MySQL 脚本](init-mysql.sh) 将新库设为 `utf8mb4 / utf8mb4_unicode_ci`，仅授予 `SELECT、INSERT、UPDATE、DELETE、CREATE、ALTER、DROP、INDEX` 八项库级权限。`GRANT` 中的 `guance\_meta` 转义了下划线，避免匹配 `guanceXmeta` 等库名。已有宽泛授权须由管理员核查，脚本不会撤回旧授权。见 [MySQL 的库级授权说明](https://dev.mysql.com/doc/refman/8.0/en/grant.html)。

[PostgreSQL 脚本](init-postgresql.sh) 创建登录角色 `scopedb` 并使其拥有 `scopedb_meta`。新角色无超级用户、建库、建角色、复制或绕过行级安全策略的权限。业务表由后续应用初始化。

## 空卷首次安装

在仓库根目录确认 `kubectl config current-context`、命名空间、默认 StorageClass 和可用容量。MySQL 和 PostgreSQL 默认分别申请 20 GiB 和 8 GiB。只需要其中一个组件时，只执行对应的命令。

```bash
kubectl get storageclass
# 仅在 middleware 不存在时创建
kubectl create namespace middleware
umask 077
work=$(mktemp -d)
cp yaml/0_mysql-statefulset.yaml yaml/2_postgresql-statefulset.yaml "$work/"
```

在受保护的本地副本中，逐个替换 `stringData` 的六个 `CHANGE_ME_...` 值。每个密码独立生成，可使用 `openssl rand -hex 32`。使用不含换行的密码，保留固定用户名。请勿把带有真实凭据的副本提交到仓库。按本地密钥管理规范保管凭据并清理副本。

**使用 root_squash NFS 时**，如果导出卷已允许 UID/GID 999 写入、驱动会递归修改卷权限，请先在 PostgreSQL 副本中去掉 `fsGroup: 999` 和 `fsGroupChangePolicy: OnRootMismatch` 两行。这样重挂时不会递归访问权限为 `0700` 的 `pgdata`。保留 `runAsUser` 和 `runAsGroup`。需要 `fsGroup` 才能写入的卷应保持默认值。

```bash
kubectl create --dry-run=server -f "$work/0_mysql-statefulset.yaml" -f "$work/2_postgresql-statefulset.yaml"
kubectl create -f "$work/0_mysql-statefulset.yaml" -f "$work/2_postgresql-statefulset.yaml"
kubectl -n middleware rollout status sts/mysql --timeout=12m
kubectl -n middleware rollout status sts/postgresql --timeout=12m
kubectl -n middleware get pods,pvc
python3 scripts/guancedb/backfill.py -n middleware
```

两个初始化容器只检查或准备凭据，不连接数据库。PostgreSQL 的初始化容器以 UID 999 将三个密码写入内存卷，文件权限为 `0400`，主容器只读挂载。数据库镜像在临时实例启动后执行可执行的 `/docker-entrypoint-initdb.d/20-guancedb.sh`，通过本机 Unix 套接字调用内嵌脚本。PostgreSQL 先运行 `10-app.sql`。就绪探针会分别验证原账号和新账号的登录。

## 在线补齐

适用于本仓库部署的 `mysql-0` 和 `postgresql-0`。需要 Python 3.9+、kubectl、可用的原管理员密码文件，以及读取和创建目标 Secret、执行 `pods/exec` 的权限。先确认集群上下文和备份，避免与其他建库或改密任务并发执行。仅补齐数据库时，无需更新 StatefulSet 或重启 Pod。

```bash
kubectl config current-context
kubectl -n middleware get pods,pvc
python3 scripts/guancedb/backfill.py -n middleware
python3 scripts/guancedb/backfill.py -n middleware --apply
python3 scripts/guancedb/backfill.py -n middleware
```

- 不带 `--apply` 只读检查。`missing` 表示库和账号均缺失，`verified` 表示通过 Service 登录和授权或属主检查。只处理单库时加 `--engine mysql` 或 `--engine postgresql`。
- `--apply` 先检查全部选中实例。库和账号均缺失时，复用有效的专用 Secret，缺失时才创建随机密码。也可以先按上表预置专用 Secret。程序不输出密码，不修改原 Secret，也不会用模板覆盖现有工作负载。
- 库、账号、凭据不匹配，或存量权限、字符集、属主不符合预期时停止。先由管理员核对再重试。原始 PostgreSQL 脚本含 `ALTER DATABASE ... OWNER`，不要直接对归属不明的存量库运行。
- 两个引擎的 DDL 不跨库回滚。中途失败请保留 Secret 和 PVC，运行只读检查，核对 Pod 日志与实际库、角色、权限后处理。重复提交清单或重启非空卷不会重放脚本。不要删除 PVC 来触发初始化。

### 后续维护

已有安装需先通过上面的检查。确需更新清单时，将 `work` 指向已保留本地存储适配的清单目录，使用以下命令预演。确认只含每个引擎的 ConfigMap、两个 Service 和 StatefulSet 后，在维护窗口去掉 `--dry-run=server`。单副本变更可能中断连接。

```bash
kubectl apply --dry-run=server -l 'app.kubernetes.io/component!=credentials' \
  -f "$work/0_mysql-statefulset.yaml" -f "$work/2_postgresql-statefulset.yaml"
```

请勿对整份清单执行 `apply` 或 `delete`。轮换密码时同步修改数据库和对应 Secret，PostgreSQL 还须重建 Pod 才会刷新内存凭据文件。若建库中断导致 Pod 未就绪，Service 可能没有后端，请先检查本地管理员连接和初始化日志。

### 应用接入

按 [GuanceDB Chart 的凭据说明](../../charts/guancedb/README.md#3-创建-secret) 配置应用。Secret 只能在同一命名空间直接引用。跨命名空间时按部署方的密钥管理方式只分发所需的业务凭据。

- 在 `middleware` 中部署 guance-meta 时，可将 `guance_meta.secret.name` 设为 `guancedb-mysql-auth`，`guance_meta.mysql.addr` 设为 `mysql.middleware:3306`，数据库为 `guance_meta`。
- ScopeDB 需要在应用 Secret 中配置 `META_SERVICE_URL`，格式为 `postgres://scopedb:<经过百分号编码的密码>@postgresql.middleware:5432/scopedb_meta`，并单独提供对象存储凭据。上表的 PostgreSQL Secret 只保存数据库密码。

### 维护脚本

两个 `init-*.sh` 是初始化 SQL 的来源。修改后用以下命令同步并检查独立 YAML。前两条只需 Python 标准库，单元测试还需 Bash 和 PyYAML。

```bash
python3 scripts/guancedb/sync-init.py --write
python3 scripts/guancedb/sync-init.py
python3 -B -m unittest discover -s scripts/guancedb -v
```
