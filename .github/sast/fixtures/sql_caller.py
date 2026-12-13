# Synthetic scanner fixture; never imported or executed by the application.
from sql_sink import execute_statement, execute_bound


def unsafe_cross_file(request, cursor):
    execute_statement(cursor, request.POST.get("query"))


def safe_cross_file(request, cursor):
    execute_bound(cursor, request.POST.get("id"))
