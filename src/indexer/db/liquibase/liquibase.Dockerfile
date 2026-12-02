# Liquibase 5 no longer bundles JDBC drivers, so add the PostgreSQL driver at a pinned
# version, verified against its SHA-256 (the SHA-1 matches the one Maven Central publishes).
# Downloaded from PgJDBC's GitHub release, not Maven Central: the workflows run on GitHub,
# and Maven Central intermittently fails the download from their shared IPs. Same bytes.
FROM liquibase/liquibase:5.0.4
ADD --chmod=644 --checksum=sha256:73914527305a40cce504b0d3d90b23caf565136912d607ae8ae7c5895512332c \
    https://github.com/pgjdbc/pgjdbc/releases/download/REL42.7.14/postgresql-42.7.14.jar \
    /liquibase/lib/postgresql-42.7.14.jar
