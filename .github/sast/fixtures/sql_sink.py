# Synthetic scanner fixture; never imported or executed by the application.
def execute_statement(cursor, statement):
    cursor.execute(statement)


def execute_bound(cursor, value):
    cursor.execute("SELECT id FROM example WHERE id = %s", [value])
