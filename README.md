# binaries

Generated binary files, kept off `develop` so its history stays small. Paths mirror the
repository's: a file here in `data/models/` is used at that path in a checkout of
`develop`:

    git fetch origin binaries
    git checkout origin/binaries -- data/models

The branch has no history. Each workflow that writes here replaces only its own folder, keeps the
rest, and force-pushes the result as one new commit.

| path | written by | what |
| --- | --- | --- |
| `data/models/proposals-*.npz` | `train.yml` | the proposal filter: the model that scores proposed feeds, trained on past reviews |
