# NexRush VPM listing

Install and update free NexRush VRChat avatar tools in ALCOM or the VRChat Creator Companion (VCC). Listed: VR Dance Mirror, Echo Easy, Echo Portals and PlotPhysics (beta: turn on **Show pre-release packages** to see it).

[Add to VCC](vcc://vpm/addRepo?url=https%3A%2F%2Fnexrushvr.github.io%2Fvpm%2Findex.json) · [Listing URL for manual setup](https://nexrushvr.github.io/vpm/index.json)

VR Dance Mirror, Echo Easy and Echo Portals need VRCFury: add the [VRCFury listing](https://vcc.vrcfury.com) first. PlotPhysics doesn't need it. If you previously installed a tool from a `.unitypackage`, keep its generated files outside the old tool folder before deleting that folder under `Assets/`.

## Release channels

- Publish stable releases with a permanent `vX.Y.Z` tag. ALCOM and VCC offer the highest stable version by default.
- Publish betas as GitHub pre-releases with a permanent `vX.Y.Z-beta.N` tag. Enable **Show pre-release packages** in ALCOM or VCC to see them.
- Set `.vpm/package.json` to the base version `X.Y.Z`. The builder writes the full tagged version into the ZIP. Keep published tags and ZIPs fixed so older versions remain available for rollback.

## First-time setup

1. In the listing repository, go to **Settings** > **Pages**. Under **Build and deployment**, set **Source** to **GitHub Actions**.
2. In each package repository, set the `VPM_DISPATCH_TOKEN` repository secret to a fine-grained GitHub personal access token scoped to `NexRushVr/vpm` with **Actions: Read and write**.
3. Add a repository to `source.json` only after it has at least one published release. The pinned listing builder fails on repositories with zero releases.

## Release a package

Keep GitHub immutable releases disabled on package repositories. The workflow attaches the ZIP after the release is published.

Use the following as `.github/workflows/release.yml` in the package repository. In the VR Dance Mirror example, the package lives in `Assets/VRDanceMirror`. The reusable workflow defaults to `.vpm/package.json` and adds the repository root's `README.md` to the zip. VR Dance Mirror ships its own `README.md` inside the package folder, so it passes `readme: ""` (the builder refuses a second README).

```yaml
name: Release VR Dance Mirror

on:
  release:
    types: [published]
  workflow_dispatch:
    inputs:
      tag:
        type: string
        required: true

jobs:
  vpm:
    permissions:
      contents: write
    uses: NexRushVr/vpm/.github/workflows/package-release.yml@main
    with:
      tag: ${{ github.event.release.tag_name || inputs.tag }}
      package-dir: Assets/VRDanceMirror
      readme: ""
    secrets:
      VPM_DISPATCH_TOKEN: ${{ secrets.VPM_DISPATCH_TOKEN }}
```

## Build a zip locally

From the package repository, run the builder from a checkout of this repository with Python 3.10.

```sh
python ../vpm/tools/build_vpm_zip.py --package-dir Assets/VRDanceMirror --manifest .vpm/package.json --tag v0.9.6-beta.1 --out dist --timestamp "$(git log -1 --format=%ct)"
```

Check out the tag first: the command above reads the commit time of whatever is checked out. Every file in the zip gets that date. VCC keeps those dates and Unity uses them to see that scripts changed, so two versions must not share a fixed date. Zip dates have 2-second steps: commits for two versions need to be at least 2 seconds apart.

VR Dance Mirror ships its own README inside the package folder; for a package that doesn't, add `--readme README.md` to put the repository README in the zip. The builder prints the archive path and SHA-256 hash.

## Maintenance

The listing rebuilds on pushes to `main`, manual dispatches, and dispatches from a package release workflow. Renew the token before it expires and update each repository secret.

To rebuild the listing manually, run `gh workflow run build-listing.yml -R NexRushVr/vpm`.

## Credits

The website and listing workflow are based on VRChat's [VPM Package Listing Template](https://github.com/vrchat-community/template-package-listing), which VRChat publishes for creators to host their own listings. The listing is built with VRChat's [package-list-action](https://github.com/vrchat-community/package-list-action).

This project is AI-assisted.
