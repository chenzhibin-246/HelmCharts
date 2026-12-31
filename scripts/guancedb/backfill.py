"""Check or initialize metadata on existing single-instance middleware Pods."""
import argparse
import base64
import json
import secrets
import subprocess
from pathlib import Path

# kubectl exec receives static commands. Passwords and SQL travel only over stdin.
MYSQL = "mysql"
PG = "postgresql"
SECRET = {
    MYSQL: ("guancedb-mysql-auth", "metadataMySQLPassword"),
    PG: ("scopedb-postgresql-auth", "SCOPEDB_DB_PASSWORD"),
}
ADMIN = {
    MYSQL: 'export MYSQL_PWD="$(cat /run/secrets/mysql/MYSQL_ROOT_PASSWORD)"',
    PG: 'export PGPASSWORD="$(cat /run/secrets/postgresql/postgres-password)" PGCONNECT_TIMEOUT=5',
}
OPTIONS = {
    MYSQL: "--user=root --protocol=socket --socket=/var/run/mysqld/mysqld.sock",
    PG: "--no-password --username=postgres --host=/var/run/postgresql",
}
COUNT = {
    MYSQL: """SELECT (SELECT count(*) FROM mysql.user WHERE User='guance_meta'),
                     (SELECT count(*) FROM information_schema.schemata WHERE schema_name='guance_meta');""",
    PG: """SELECT (SELECT count(*) FROM pg_roles WHERE rolname='scopedb'),
                  (SELECT count(*) FROM pg_database WHERE datname='scopedb_meta');""",
}
LOGIN = {
    MYSQL: "mysql --protocol=TCP -h mysql --ssl-mode=REQUIRED --connect-timeout=5 "
           "-u guance_meta -D guance_meta --raw -BN",
    PG: "PGCONNECT_TIMEOUT=5 psql -X -w -qAt -v ON_ERROR_STOP=1 -h postgresql "
        "-U scopedb -d scopedb_meta",
}


def kubectl(namespace, *args, data=None):
    # Avoid echoing DB errors, Secret bodies or arguments containing sensitive data.
    proc = subprocess.run(["kubectl", "-n", namespace, *args], input=data,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    if proc.returncode:
        raise RuntimeError(f"kubectl {args[0]} {args[1]} failed in {namespace} (exit {proc.returncode})")
    return proc.stdout.decode().strip()


def execute(namespace, db, command, data):
    return kubectl(namespace, "exec", "-i", db + "-0", "-c", db, "--",
                   "bash", "-euc", command, data=data)


def counts(namespace, db):
    client = "mysql -BN" if db == MYSQL else "psql -X -qAt -v ON_ERROR_STOP=1 -d postgres"
    result = execute(namespace, db, f"{ADMIN[db]}\n{client} {OPTIONS[db]}", COUNT[db].encode())
    return result.replace("|", " ").split()


def password_from_secret(namespace, db):
    name, key = SECRET[db]
    obj = kubectl(namespace, "get", "secret", name, "--ignore-not-found", "-o", "json")
    if not obj:
        return None
    fields = json.loads(obj).get("data", {})
    if db == MYSQL and base64.b64decode(fields.get("metadataMySQLUsername", "")) != b"guance_meta":
        raise RuntimeError(f"{name} has the wrong username")
    password = base64.b64decode(fields.get(key, ""), validate=True)
    if not password or password.startswith(b"CHANGE_ME") or any(c in password for c in b"\x00\r\n"):
        raise RuntimeError(f"invalid {name}/{key}")
    return password


def create_secret(namespace, db):
    name, key = SECRET[db]
    fields = {key: secrets.token_hex(32)}
    if db == MYSQL:
        fields["metadataMySQLUsername"] = "guance_meta"
    obj = {
        "apiVersion": "v1", "kind": "Secret", "type": "Opaque", "stringData": fields,
        "metadata": {"name": name, "namespace": namespace,
                     "labels": {"app": db, "app.kubernetes.io/component": "credentials"}},
    }
    kubectl(namespace, "create", "-f", "-", "-o", "name", data=json.dumps(obj).encode())
    password = fields[key].encode()
    if password_from_secret(namespace, db) != password:
        raise RuntimeError(f"{name} changed during creation")
    return password


def verify(namespace, db, password):
    if db == MYSQL:
        query = ("SELECT CURRENT_USER(), DATABASE(), @@character_set_database, @@collation_database;\n"
                 "SHOW GRANTS;\n")
        command = "IFS= read -r MYSQL_PWD\nexport MYSQL_PWD\n"
        expected = "guance_meta@%\tguance_meta\tutf8mb4\tutf8mb4_unicode_ci"
    else:
        query = """SELECT current_user, current_database(), pg_get_userbyid(datdba),
                    rolcanlogin, rolsuper, rolcreaterole, rolcreatedb, rolreplication, rolbypassrls,
                    has_schema_privilege('public', 'CREATE')
                    FROM pg_database JOIN pg_roles ON rolname = current_user
                    WHERE datname = current_database();\n"""
        command = "IFS= read -r PGPASSWORD\nexport PGPASSWORD\n"
        expected = "scopedb|scopedb_meta|scopedb|t|f|f|f|f|f|t"
    output = execute(namespace, db, command + LOGIN[db], password + b"\n" + query.encode())
    rows = output.splitlines()
    if not rows or rows[0] != expected:
        raise RuntimeError(f"{db} metadata identity, defaults, privileges or owner mismatch")
    if db == MYSQL:
        grants = [line.replace("`", "") for line in rows[1:]]
        suffix = r" ON guance\_meta.* TO guance_meta@%"
        required = {"SELECT", "INSERT", "UPDATE", "DELETE", "CREATE", "ALTER", "DROP", "INDEX"}
        if (len(grants) != 2 or grants[0] != "GRANT USAGE ON *.* TO guance_meta@%"
                or not grants[1].endswith(suffix)
                or set(grants[1][len("GRANT "):-len(suffix)].split(", ")) != required):
            raise RuntimeError("unexpected guance_meta grants; check underscores and privileges manually")


def inspect(namespace, db):
    state = counts(namespace, db)
    password = password_from_secret(namespace, db)
    if state == ["0", "0"]:
        return "missing", password
    if state != ["1", "1"] or password is None:
        raise RuntimeError(f"{db} has conflicting or incomplete metadata. "
                           f"Check the account, database and {SECRET[db][0]}")
    verify(namespace, db, password)
    return "verified", password


def initialize(namespace, db, password):
    source = Path(__file__).with_name(f"init-{db}.sh").read_bytes()
    if password is None:
        password = create_secret(namespace, db)
    if counts(namespace, db) != ["0", "0"] or password_from_secret(namespace, db) != password:
        raise RuntimeError(f"{db} changed after preflight; stopped")
    variable = "GUANCE_META_DB_PASSWORD" if db == MYSQL else "SCOPEDB_DB_PASSWORD"
    command = f"IFS= read -r {variable}\nexport {variable}\n{ADMIN[db]}\nexec bash -s -- {OPTIONS[db]}"
    execute(namespace, db, command, password + b"\n" + source)
    if inspect(namespace, db)[0] != "verified":
        raise RuntimeError(f"{db} initialization failed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-n", "--namespace", required=True)
    parser.add_argument("--engine", choices=(MYSQL, PG, "both"), default="both")
    parser.add_argument("--apply", action="store_true", help="create missing accounts, databases and Secrets")
    args = parser.parse_args()
    engines = (MYSQL, PG) if args.engine == "both" else (args.engine,)
    # Inspect both databases before permitting the first write.
    plan = {db: inspect(args.namespace, db) for db in engines}
    for db, (state, password) in plan.items():
        print(f"{args.namespace}/{db}: {state}, Secret {SECRET[db][0]} "
              f"({'present' if password else 'absent'})", flush=True)
        if state == "missing" and args.apply:
            initialize(args.namespace, db, password)
            print(f"{db}: initialized and verified via Service", flush=True)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as error:
        raise SystemExit(str(error)) from None
