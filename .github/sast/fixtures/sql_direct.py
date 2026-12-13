# Synthetic scanner fixture; never imported or executed by the application.
def unsafe_direct(request, cursor):
    query = request.GET.get("query")
    cursor.execute(query)


def safe_bound(request, cursor):
    cursor.execute("SELECT id FROM example WHERE id = %s", [request.GET.get("id")])
