# Django Admin drafts

Draft-capable Admin classes use `DraftableAdminMixin` to persist form state
outside the canonical model until the user explicitly clicks an Admin Save
action.

## Lifecycle

- Opening a form does not create a database draft.
- The first changed field or file selection creates a draft through the draft
  API.
- Subsequent changes are debounced and saved to the draft only.
- Internal file bytes remain in `AdminDraftAttachment` until publication.
- Attachment replacement increments the draft revision, like a form save.
- An explicit Admin Save runs the normal Admin save lifecycle, then deletes the
  draft and staged attachment after the canonical save succeeds.
- Discard and expiration delete the draft and staged attachment without
  touching the canonical object.
- Existing-object drafts are owner-scoped. Superusers may directly edit other
  users' drafts; the owner remains unchanged and `last_saved_by` records the
  editor.

## Conflict resolution

Before publishing an existing-object draft, the Admin compares its base
snapshot, the latest canonical values, and the draft. Changes to separate
fields and identical changes merge automatically. When both sides changed a
field differently, the form shows the original, current, and draft values and
asks which value to keep. M2M and inline collections are treated as whole-group
conflicts rather than merged by list position.
Staged file replacements are compared with the canonical file identity. Choosing
the saved file discards the staged bytes; choosing the staged file keeps it in
the draft for the later explicit Save.
Attachment uploads also include the draft revision and staged-file identity. If
another session replaces that staged file first, the upload is rejected and the
user can keep the newer file or explicitly replace it with their selection.
An upload failure stays visible with retry/discard choices. Form fields can still
autosave, but controlled navigation and Admin Save remain blocked until the
selected file is staged successfully or explicitly discarded.

Applying choices updates and rebases the draft only; it does not save the
canonical model. The user must review the rebased form and explicitly click
Admin Save to publish. Stale autosaves from another tab follow the same
three-way comparison; overlapping changes pause autosaving until the user
resolves them.

Draft API payloads validate their form-section structure. A malformed existing
draft is shown read-only with a discard option rather than failing during form
restoration. Draft-save requests must include a non-negative integer revision;
missing, boolean, string, and negative revisions are rejected.

## Retention and scheduled cleanup

`AdminDraftConfiguration` defaults to 90 days of retention and a 10 MB staged
attachment limit. Expiration is performed by the existing
`expire_admin_drafts` management command:

```bash
python manage.py expire_admin_drafts --batch-size 100
```

Deployed environments run the same command through the `ExpireDrafts` Docker
Lambda in `BackendStack`. EventBridge Scheduler invokes it weekly on Sunday at
03:00 in `America/New_York`. The schedule uses a dedicated invocation role and
the Lambda writes command output and failures to its CloudWatch log group.

## Current-version view

Conflict pages can link to `view_current=1`. This is a user-interface view of
the canonical values, not a separate authorization boundary. The page shows a
banner with a link back to draft mode and disables form controls and in-form
navigation in the browser. The normal Admin and draft permissions continue to
govern actual saves and draft API operations.

## Feature switch

Disabling `AdminDraftConfiguration.drafts_enabled` prevents new draft creation,
autosaves, attachment uploads, and publication. Existing drafts remain
readable and discardable. Forms without an existing draft use the normal Admin
form and save only when the user explicitly clicks Save. An existing draft is
shown read-only and non-persistent until the feature is enabled again or the
draft is discarded.

## Troubleshooting

- Check the Admin draft status indicator for pending, saved, disabled, upload,
  or conflict states.
- Inspect the `ExpireDrafts` Lambda log group for scheduled cleanup failures.
- Run the management command manually when validating retention or recovering
  from a failed scheduled invocation.
- A `409` from the lazy-create endpoint means another draft already exists for
  the same existing object; reload the form to resume that draft rather than
  overwriting it.
