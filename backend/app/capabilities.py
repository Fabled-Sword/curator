"""What each account may do, and what each route needs.

Six capabilities:

- view: browse the library, its pictures, tags, artists and series.
- share: save pictures for sharing (a copy sized for chat).
- tag: add, remove and confirm tags, and accept or dismiss suggestions.
- curate: arrange the library: artists, aliases, collections, series, hiding,
  merging, saved searches.
- delete: remove pictures, posts, artists or tags from the library.
- admin: settings, imports, backups, workers, ML jobs, clean-up, and people
  (accounts and invites).

A role is a preset: an admin can do everything, an editor everything but
admin, a viewer can view and share. An account's `can_tag`, when set, adds or
removes tag on top of its role.

`ROUTES` names the capability for every route, keyed by its endpoint
(`blueprint.function`). OPEN routes need no account (the gate never checks
them); AGENT routes are the GPU agent's, opened by its token or by an admin.
tests/test_capabilities.py fails when a route has no entry, or an entry
names no route.
"""

from __future__ import annotations

VIEW = "view"
SHARE = "share"
TAG = "tag"
CURATE = "curate"
DELETE = "delete"
ADMIN = "admin"
CAPABILITIES = (VIEW, SHARE, TAG, CURATE, DELETE, ADMIN)

OPEN = "open"
AGENT = "agent"

ROLE_CAPABILITIES: dict[str, frozenset[str]] = {
    "admin": frozenset(CAPABILITIES),
    "editor": frozenset({VIEW, SHARE, TAG, CURATE, DELETE}),
    "viewer": frozenset({VIEW, SHARE}),
}


def capabilities_of(role: str, can_tag: bool | None) -> frozenset[str]:
    caps = set(ROLE_CAPABILITIES.get(role, ()))
    if can_tag is True:
        caps.add(TAG)
    elif can_tag is False:
        caps.discard(TAG)
    return frozenset(caps)


def allows(role: str, can_tag: bool | None, needed: str) -> bool:
    if needed == AGENT:
        needed = ADMIN
    return needed in capabilities_of(role, can_tag)


ROUTES: dict[str, str] = {
    # --- open: the container's health check, signing in, the app's own page ---
    "api.get_health": OPEN,
    "auth.login": OPEN,
    "auth.register": OPEN,
    "auth.logout": OPEN,
    "auth.me": OPEN,
    "auth.invite_info": OPEN,
    "frontend.serve_spa": OPEN,
    "frontend.serve_content": VIEW,
    "frontend.serve_thumb": VIEW,
    # A share link: anyone holding its token sees one collection or post,
    # read-only (api/shared.py). The token is the permission.
    "shared.shared_item": OPEN,
    "frontend.serve_shared_content": OPEN,
    "frontend.serve_shared_thumb": OPEN,

    # --- your own account ---
    "auth.change_password": VIEW,

    # --- browsing ---
    # The nav's status dot and activity chip show on every page.
    "system_health.system_health": VIEW,
    "system_activity.get_summary": VIEW,
    "gallery.scroll": VIEW,
    "gallery.similar": VIEW,
    "gallery.describe_status": VIEW,
    "gallery.describe": VIEW,
    "gallery.timeline": VIEW,
    "gallery.facets": VIEW,
    "gallery.related_tags": VIEW,
    "gallery.jump": VIEW,
    "gallery.image_detail": VIEW,
    "artist.overview": VIEW,
    "artist.images": VIEW,
    "artist.banner": VIEW,
    "artist.avatar": VIEW,
    "artists.autocomplete": VIEW,
    "artists.names": VIEW,
    "artists.directory": VIEW,
    "aliases.list_aliases": VIEW,
    "attachments.download": VIEW,
    "collections.list_collections": VIEW,
    "collections.collections_of_image": VIEW,
    "collections.get_collection": VIEW,
    # Anyone may keep collections; each route checks the caller's own access
    # (owner, editor, or a release that reaches them) in services/sharing.py.
    "collections.create_collection": VIEW,
    "collections.update_collection": VIEW,
    "collections.delete_collection": VIEW,
    "collections.add_images": VIEW,
    "collections.remove_images": VIEW,
    "collections.get_sharing": VIEW,
    "collections.put_sharing": VIEW,
    "heads.status": VIEW,
    "heads.auto_apply_status": VIEW,
    "platforms.list_platforms": VIEW,
    "provenance.image_provenance": VIEW,
    "provenance.post_provenance": VIEW,
    # Each account's own saved searches, so any account may keep them.
    "saved_searches.list_saved": VIEW,
    "saved_searches.opened_saved": VIEW,
    "saved_searches.create_saved": VIEW,
    "saved_searches.update_saved": VIEW,
    "saved_searches.delete_saved": VIEW,
    "saved_searches.order_saved": VIEW,
    "showcase.random_showcase": VIEW,
    # Posts: anyone signed in reads the ones released to them; editors write
    # and release them (api/release_posts.py).
    "release_posts.list_posts": VIEW,
    "release_posts.get_post": VIEW,
    # A viewer's home: what opened to it most recently (api/home.py).
    "home.newly_opened": VIEW,
    "suggestions.get_suggestions": VIEW,
    "suggestions.bulk_suggestions": VIEW,
    "suggestions.per_image_suggestions": VIEW,
    "tags.autocomplete": VIEW,
    "tags.directory": VIEW,
    "tags.list_tags_for_image": VIEW,
    "tags.tag_grounding": VIEW,
    "tags.get_tag": VIEW,
    "tags.list_tag_aliases": VIEW,
    "tags.common_tags": VIEW,
    "tags.series_pages": VIEW,
    "tags.series_list": VIEW,
    # Each account keeps its own place in a series it reads.
    "tags.series_progress_get": VIEW,
    "tags.series_progress_put": VIEW,
    # The blurred copy of a page a reader hasn't been given yet; it answers
    # only to a reader the page is locked for.
    "tags.series_locked_page": VIEW,
    # A character's page: anyone reads it; taking the character off one of
    # its references is tagging.
    # Finding a picture you already have (gallery.lookup) shows only what
    # the account sees, so anyone may ask.
    "gallery.lookup": VIEW,
    "characters.character_page": VIEW,
    "characters.not_this_character": TAG,

    # --- sharing ---
    "gallery.share_image": SHARE,
    "gallery.share_zip": SHARE,

    # --- tagging ---
    "tags.create_tag": TAG,
    "tags.add_tag_to_image": TAG,
    "tags.remove_tag_from_image": TAG,
    "tags.confirm_tag_on_image": TAG,
    "tags.update_tag": TAG,
    "tags.bulk_add_tag": TAG,
    "tags.bulk_remove_tag": TAG,
    "suggestions.accept_suggestion": TAG,
    "suggestions.dismiss_suggestion": TAG,
    "suggestions.undismiss_suggestion": TAG,
    "suggestions.bulk_accept_suggestion": TAG,

    # --- curating ---
    "artists.create_or_get": CURATE,
    "artists.rename": CURATE,
    "artists.put_profile": CURATE,
    "artists.merge": CURATE,
    "artists.remove_alias": CURATE,
    "artists.dismiss_duplicate": CURATE,
    # Who an artist's pictures are released to, and from when.
    "artists.get_releases": CURATE,
    "artists.put_releases": CURATE,
    "artists.release_many": CURATE,
    "aliases.create_alias": CURATE,
    "aliases.remove_alias": CURATE,
    "sources.reassign_source": CURATE,
    # Editors' tools drawn from the whole library: duplicates and merges,
    # posters, character clusters, series suggestions and proposals, CCIP
    # matches and tag usage. Viewers see only what is released to them
    # (services/visibility.py), so these are closed to them, not filtered.
    "artists.merge_preview": CURATE,
    "artists.aliases": CURATE,
    "artists.duplicates": CURATE,
    "artists.posters": CURATE,
    "artists.posters_preview": CURATE,
    "ccip.overview": CURATE,
    "ccip.image_detail": CURATE,
    "character_proposals.list_proposals": CURATE,
    "character_proposals.get_proposal": CURATE,
    "admin.tag_usage_count": CURATE,
    "tags.tag_stats": CURATE,
    "tags.tags_top": CURATE,
    "tags.series_suggestions_list": CURATE,
    "tags.series_proposals_list": CURATE,
    "character_proposals.name_proposal": CURATE,
    "character_proposals.dismiss_proposal": CURATE,
    "release_posts.create_post": CURATE,
    "release_posts.update_post": CURATE,
    "release_posts.delete_post": CURATE,
    "release_posts.set_post_images": CURATE,
    "release_posts.add_post_images": CURATE,
    "release_posts.get_post_releases": CURATE,
    "release_posts.put_post_releases": CURATE,
    "release_posts.preview_post": CURATE,
    # Share links to a collection (its owner's) or a post (api/share_links.py).
    "share_links.list_links": CURATE,
    "share_links.create_link": CURATE,
    "share_links.update_link": CURATE,
    "share_links.revoke_link": CURATE,
    "gallery.hidden_review": CURATE,
    "gallery.hidden_review_keep": CURATE,
    "gallery.hidden_review_unhide": CURATE,
    "gallery.set_kept_from_viewers": CURATE,
    "tags.merge_tag": CURATE,
    "admin.tag_merge": CURATE,
    "tags.series_add": CURATE,
    "tags.series_remove": CURATE,
    "tags.series_set_page_number": CURATE,
    "tags.series_cover": CURATE,
    "tags.series_locked_pages_set": CURATE,
    "tags.series_chapter_create": CURATE,
    "tags.series_chapter_update": CURATE,
    "tags.series_chapter_delete": CURATE,
    "tags.series_from_post": CURATE,
    "tags.series_add_post": CURATE,
    "tags.series_place_pending": CURATE,
    "tags.series_suggestion_accept": CURATE,
    "tags.series_suggestion_dismiss": CURATE,
    "tags.series_suggestions_rescan": CURATE,
    "tags.series_proposal_accept": CURATE,
    "tags.series_proposal_dismiss": CURATE,
    "tags.series_proposals_dismiss_artist": CURATE,
    "tags.series_proposals_scan": CURATE,

    # --- deleting from the library ---
    "admin.artist_cascade_delete": DELETE,
    "admin.images_bulk_delete": DELETE,
    "admin.tag_delete": DELETE,
    "artists.posters_remove": DELETE,

    # --- running the install ---
    "admin.tags_prune_unused": ADMIN,
    "admin.posts_prune_bare": ADMIN,
    "admin.posts_reconcile_duplicates": ADMIN,
    "admin.tags_reset_content": ADMIN,
    "admin.tags_normalize": ADMIN,
    "admin.db_stats": ADMIN,
    "admin.trigger_vacuum": ADMIN,
    "admin.trigger_reextract_archives": ADMIN,
    "admin.trigger_prune_missing_files": ADMIN,
    "admin.trigger_reclaim_attachments": ADMIN,
    "admin.trigger_import_unimported": ADMIN,
    "admin.trigger_import_folder_cleanup": ADMIN,
    "admin.trigger_dedup_videos": ADMIN,
    "admin.maintenance_task_result": ADMIN,
    "cleanup.min_dim_preview": ADMIN,
    "cleanup.min_dim_delete": ADMIN,
    "cleanup.audit_create": ADMIN,
    "cleanup.audit_get": ADMIN,
    "cleanup.audit_history": ADMIN,
    "cleanup.audit_apply": ADMIN,
    "cleanup.audit_cancel": ADMIN,
    "cleanup.audit_pairs": ADMIN,
    "cleanup.audit_pairs_keep": ADMIN,
    "gallery.describe_setup": ADMIN,
    "gpu.get_token": ADMIN,
    "gpu.rotate_token": ADMIN,
    "gpu.backfill": ADMIN,
    "gpu.reprocess": ADMIN,
    "gpu.retry_errors": ADMIN,
    "gpu.errors": ADMIN,
    "gpu.errors_triage": ADMIN,
    "gpu.errors_recover": ADMIN,
    "gpu.names_enqueue": ADMIN,
    "gpu.heads_enqueue": ADMIN,
    "gpu.text_status": ADMIN,
    "gpu.text_translation_needs": ADMIN,
    "heads.train": ADMIN,
    "heads.auto_apply": ADMIN,
    "heads.metrics": ADMIN,
    "import_admin.folder_state": ADMIN,
    "import_admin.trigger_scan": ADMIN,
    "import_admin.status": ADMIN,
    "import_admin.list_tasks": ADMIN,
    "import_admin.retry_failed": ADMIN,
    "import_admin.clear_stuck": ADMIN,
    "import_admin.clear_completed": ADMIN,
    "ml_admin.embedder_models": ADMIN,
    "ml_admin.get_settings": ADMIN,
    "ml_admin.patch_settings": ADMIN,
    "ml_admin.trigger_backfill": ADMIN,
    "settings.get_import_settings": ADMIN,
    "settings.update_import_settings": ADMIN,
    "settings.wip_title_scan": ADMIN,
    "settings.system_stats": ADMIN,
    "settings.translation_status": ADMIN,
    "settings.translation_test": ADMIN,
    "settings.translation_probe": ADMIN,
    "settings.translation_run": ADMIN,
    "settings.translation_retranslate": ADMIN,
    "system_activity.get_queues": ADMIN,
    "system_activity.get_workers": ADMIN,
    "system_activity.list_runs": ADMIN,
    "system_activity.list_failures": ADMIN,
    "system_backup.trigger_db_backup": ADMIN,
    "system_backup.trigger_media_backup": ADMIN,
    "system_backup.media_coverage": ADMIN,
    "system_backup.list_offsite_dumps": ADMIN,
    "system_backup.restore_test_offsite": ADMIN,
    "system_backup.restore_from_offsite": ADMIN,
    "system_backup.fetch_missing_files": ADMIN,
    "system_backup.list_runs": ADMIN,
    "system_backup.get_run": ADMIN,
    "system_backup.patch_run": ADMIN,
    "system_backup.trigger_restore": ADMIN,
    "system_backup.restore_test_local": ADMIN,
    "system_backup.delete_run": ADMIN,
    "system_backup.get_settings": ADMIN,
    "system_backup.get_destination": ADMIN,
    "system_backup.patch_destination": ADMIN,
    "system_backup.delete_destination": ADMIN,
    "system_backup.try_destination": ADMIN,
    "system_backup.patch_settings": ADMIN,
    "thumbnails.trigger_backfill": ADMIN,
    "workers.list_lanes": ADMIN,
    "workers.update_lane": ADMIN,
    "auth.finish_setup_guide": ADMIN,
    "people.list_people": ADMIN,
    # Names and ids only, for choosing who to share or release to.
    "people.directory": CURATE,
    "people.releases_summary": ADMIN,
    "people.update_person": ADMIN,
    "people.reset_password": ADMIN,
    "people.create_invite": ADMIN,
    "people.revoke_invite": ADMIN,
    "people.create_group": ADMIN,
    "people.rename_group": ADMIN,
    "people.delete_group": ADMIN,
    "people.set_group_members": ADMIN,
    "people.get_sign_in": ADMIN,
    "people.update_sign_in": ADMIN,

    # --- the GPU agent (its token, or an admin) ---
    "gpu.status": AGENT,
    "gpu.lease": AGENT,
    "gpu.heartbeat": AGENT,
    "gpu.submit": AGENT,
    "gpu.submit_embedding": AGENT,
    "gpu.submit_names": AGENT,
    "gpu.submit_heads": AGENT,
    "gpu.submit_text": AGENT,
    "gpu.fail": AGENT,
    "gpu.release": AGENT,
}
