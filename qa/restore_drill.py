"""Exercise pg_dump/restore inside a dedicated disposable local test container."""

import subprocess
from uuid import uuid4

CONTAINER = "dm-phase10-test"


def run(*args, data=None):
    return subprocess.run(
        ["docker", "exec", "-i", "-u", "postgres", CONTAINER, *args],
        input=data, stdout=subprocess.PIPE, check=True,
    ).stdout


def sql(database, statement):
    return run("psql", "-XAtq", "-v", "ON_ERROR_STOP=1", "-d", database, "-c", statement)


def main():
    # Copy only schema from the migrated test database. No real account data.
    schema = run("pg_dump", "-Fc", "--schema-only", "documind")
    source = "fixture_" + uuid4().hex
    target = "restored_" + uuid4().hex
    created = []
    try:
        for name in (source, target):
            run("createdb", name)
            created.append(name)
        run("pg_restore", "--exit-on-error", "-d", source, data=schema)
        user, doc = uuid4(), uuid4()
        sql(source, f"""
            INSERT INTO users(id,email,password_hash) VALUES ('{user}','sample@example.org','fixture');
            INSERT INTO documents(id,user_id,filename,storage_key,status,size_bytes,page_count)
              VALUES ('{doc}','{user}','sample.pdf','sample','ready',42,1);
            INSERT INTO chunks(user_id,document_id,position,page_start,page_end,content,embedding)
              VALUES ('{user}','{doc}',0,1,1,'Synthetic',array_fill(1::real,ARRAY[384])::vector);
        """)
        archive = run("pg_dump", "-Fc", source)
        run("pg_restore", "--exit-on-error", "-d", target, data=archive)
        check = """
            SELECT filename,content,vector_dims(embedding) FROM documents d
            JOIN chunks c ON d.id=c.document_id AND d.user_id=c.user_id;
        """
        expected = b"sample.pdf|Synthetic|384"
        if sql(target, check).strip() != expected:
            raise RuntimeError("Document or vector missing")
        if sql(target, "SET ROLE documind_app; " + check).strip():
            raise RuntimeError("Unexpected access without tenant context")
        if sql(target, f"SET ROLE documind_app; SET documind.uid='{user}'; " + check).strip() != expected:
            raise RuntimeError("Owner read failed")
        print("Restore verified: document, chunk, vector, restricted role and tenant isolation.")
    finally:
        for name in reversed(created):
            run("dropdb", name)


if __name__ == "__main__":
    main()
