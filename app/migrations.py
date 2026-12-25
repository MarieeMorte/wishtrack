"""Идемпотентные миграции: сохраняют существующие данные, выполняются до запуска API."""
from sqlalchemy import inspect


def migrate_schema(engine):
    # create_all() уже создал отсутствующие таблицы, но не меняет старые столбцы.
    if engine.dialect.name == "postgresql":
        with engine.begin() as conn:
            conn.exec_driver_sql("ALTER TABLE product_preferences ADD COLUMN IF NOT EXISTS archive_kind VARCHAR(12)")
            if not next(c for c in inspect(conn).get_columns("offers") if c["name"] == "price")["nullable"]:
                conn.exec_driver_sql("ALTER TABLE offers ALTER COLUMN price DROP NOT NULL")
        return
    if engine.dialect.name != "sqlite":
        raise RuntimeError("Неподдерживаемая СУБД для миграции WishTrack")
    with engine.connect() as conn:
        # Явная транзакция нужна и для DDL SQLite.
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        try:
            if "archive_kind" not in {c["name"] for c in inspect(conn).get_columns("product_preferences")}:
                conn.exec_driver_sql("ALTER TABLE product_preferences ADD COLUMN archive_kind VARCHAR(12)")
            if not next(c for c in inspect(conn).get_columns("offers") if c["name"] == "price")["nullable"]:
                # В схеме WishTrack на offers нет внешних ключей: price_history
                # хранит числовой offer_id намеренно, в том числе удалённых ссылок.
                old_seq = conn.exec_driver_sql("SELECT seq FROM sqlite_sequence WHERE name='offers'").scalar() or 0
                conn.exec_driver_sql("""CREATE TABLE offers__wt_new (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, product_id INTEGER NOT NULL
                        REFERENCES products(id) ON DELETE CASCADE,
                    marketplace VARCHAR(60) NOT NULL, url VARCHAR(2083) NOT NULL,
                    price NUMERIC(12,2), updated_at DATETIME NOT NULL
                )""")
                conn.exec_driver_sql("""INSERT INTO offers__wt_new(id,product_id,marketplace,url,price,updated_at)
                    SELECT id,product_id,marketplace,url,price,updated_at FROM offers""")
                conn.exec_driver_sql("DROP TABLE offers")
                conn.exec_driver_sql("ALTER TABLE offers__wt_new RENAME TO offers")
                conn.exec_driver_sql("CREATE INDEX ix_offers_product_id ON offers(product_id)")
                # Не переиспользуем ID удалённых предложений, на которые указывает история.
                if conn.exec_driver_sql("SELECT seq FROM sqlite_sequence WHERE name='offers'").scalar() is None:
                    conn.exec_driver_sql("INSERT INTO sqlite_sequence(name,seq) VALUES ('offers',?)", (old_seq,))
                else:
                    conn.exec_driver_sql("UPDATE sqlite_sequence SET seq=max(seq,?) WHERE name='offers'", (old_seq,))
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
