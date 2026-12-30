"""``POST /search`` — hybrid retrieval without generation.

The Library "test retrieval" drawer and the eval harness call this endpoint, so it runs
exactly the same retrieval as ``/chat`` (steps 1 and 3 of plan 7.6) but deliberately
writes **no** ``query_log`` row: a retrieval probe is not a question somebody asked, and
logging it would pollute the review history and the needs-review queue.

The department boundary is resolved once, here, and handed to the SQL in
``services.retrieval`` — a client-supplied ``dept_ids`` list is only ever an intersection
filter over what the caller may already see.
"""

from __future__ import annotations

from fastapi import APIRouter

from .. import schemas, security
from ..services import retrieval

router = APIRouter(prefix="", tags=["search"])


@router.post("/search", response_model=schemas.SearchResponse)
async def search(
    payload: schemas.SearchRequest,
    user: security.CurrentUserDep,
) -> schemas.SearchResponse:
    dept_ids = await security.resolve_requested_depts(user, payload.dept_ids)
    result = await retrieval.retrieve(
        payload.query,
        dept_ids,
        top_k=payload.top_k,
        expand_query=payload.expand,
    )
    return schemas.SearchResponse(
        query=result.query,
        expanded=result.expanded,
        results=retrieval.to_citations(result.chunks),
        curated=retrieval.to_curated_hits(result.curated),
    )
