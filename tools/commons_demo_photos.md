---
title: "Local Commons demo photos and synthetic Seed cleanup"
created: 2026-12-23
agent: MaxR
---

# Local Commons demo photos and synthetic Seed cleanup

Direct Leaf composition no longer creates a Notebook Seed. A Seed is an
intentional raw capture; promotion of a real Seed retains its origin link.
This requires no schema migration. Existing production records are not changed.

The optional demo cleanup below removes only the loader's manifested provenance
Seeds linked to matching manifested demo pieces. Genuine captures are preserved,
even when authored by the demo owner. References outside the fixture manifest
cause refusal. The same local-only guards as the demo loader apply.

## Prepare the offline photo pack

From core, using the existing Python environment:

```bash
env/bin/python tools/prepare_commons_demo_photos.py /private/tmp/commons-demo-photos
```

This downloads six curated free Unsplash photos: three vintage/interior pieces
and three ceramics photos. It keeps square 2048px/400px JPEG derivatives and a
photos.json credit/source/license manifest. No original image file is kept.
The command does not use Django, an API key or the database. Photos are reused
across this explicitly fictional demo; gallery slots reuse the selected photo
and do not claim different views of an actual sale item.

The stock images are used under https://unsplash.com/license. The photographer
and canonical photo-page URL are recorded for each image. This is a fixed local
fixture pack, not an Unsplash API integration. No network requests occur while
the Django demo command runs or when the app reads local media.

## CTO-run local update

The prepared pack is already available at the path below for this session.
After reviewing the code/command, the CTO runs this against the demo profile:

```bash
env/bin/python app/manage.py demo_seed_commons --clear-generated-seeds --photo-dir /private/tmp/commons-demo-photos --settings=mixtape.settings.demo_seed_commons
```

It updates the existing demo galleries and removes the old generated Notebook
copies. Demo identities, owner password, pieces, offerings and schedules remain.
It prints the number of synthetic Seeds removed. Rerunning is idempotent.
Credits are also retained in the existing demo ownership manifest.

This deletes the synthetic Seed rows; there is no automatic undo for those rows.
They are intentionally redundant provenance copies, while the corresponding
Leaves remain. It does not delete user raw captures. Earlier placeholder media
remain owned by the manifest for the existing guarded purge process. Do not use
--reset/--purge merely to apply these updates: those replace/remove the demo and
its accounts. No production cleanup is part of this work.
