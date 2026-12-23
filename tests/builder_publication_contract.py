"""Verify the shared builder digest and repository-specific selectors."""

SHARED_BUILDER_IMAGE = (
    "ghcr.io/f5-sales-demo/docs-builder@sha256:"
    "ab3f2aa8e8acbf438e8a97804e3661ca91093720960a2388f9cb30a57371a26d"
)
SHARED_BUILDER_SELECTOR = (
    "${{ github.repository == 'f5-sales-demo/certificate-management' && "
    "'ghcr.io/f5-sales-demo/docs-builder:latest' || '" + SHARED_BUILDER_IMAGE + "' }}"
)


def require_shared_builder_selector(selector: str) -> str:
    """Reject extra branches, foreign repositories and a changed shared digest."""
    assert selector == SHARED_BUILDER_SELECTOR
    return SHARED_BUILDER_IMAGE
