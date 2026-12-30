"""Service layer: everything that talks to something other than the HTTP client.

Routers stay thin and import from here; nothing in this package may import a router, and
``llm`` may not import ``retrieval`` at runtime (the dependency runs the other way through
``expansion``). Keeping this file free of imports means importing one service never drags
in Docling, torch or httpx clients that the importing process does not need.
"""
