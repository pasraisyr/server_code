"""HTTP routers.

Deliberately empty of imports: ``app.main`` imports the individual modules by name, so a
router that pulls a heavy optional dependency (exporters, Docling) never becomes a side
effect of importing this package.
"""
