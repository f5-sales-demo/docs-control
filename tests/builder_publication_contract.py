"""Verify the shared builder digest and repository-specific selectors."""

SHARED_BUILDER_IMAGE = (
    "ghcr.io/f5-sales-demo/docs-builder@sha256:"
    "8fcc5e4171f6b4cb44133e44619aaca352d168b5a34e0c95a5715041d721bcda"
)
ANSIBLE_BUILDER_IMAGE = (
    "ghcr.io/f5-sales-demo/docs-builder@sha256:"
    "420b4b705f59dda93492d151f65a3f83135517eeac61cbc75c1dbe950f46625f"
)
SHARED_BUILDER_SELECTOR = (
    f"${{{{ github.repository == 'f5-sales-demo/ansible' && '{ANSIBLE_BUILDER_IMAGE}' "
    "|| github.repository == 'f5-sales-demo/certificate-management' && "
    "'ghcr.io/f5-sales-demo/docs-builder:latest' || '" + SHARED_BUILDER_IMAGE + "' }}"
)


def require_shared_builder_selector(selector: str) -> str:
    """Reject extra branches, foreign repositories and a changed shared digest."""
    assert selector == SHARED_BUILDER_SELECTOR
    return SHARED_BUILDER_IMAGE
