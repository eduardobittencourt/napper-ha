# Third-party notices

The MIT License covers the original Home Assistant integration code and the
independently written Python API client in this repository.

## Vendor artwork and trademarks

The official Napper app icons (`custom_components/napper/brand/icon.png` and
`custom_components/napper/brand/icon@2x.png`) are vendor artwork excluded from
this project's MIT License. Rights to the artwork and trademarks remain with
**Napper AB** and their respective owners. Their inclusion solely identifies
the product supported by this independent community integration and does not
imply any relationship, affiliation, sponsorship, or endorsement.

The icons were retrieved unmodified on 2026-12-16 from the official
[Napper AB app listing on Google Play](https://play.google.com/store/apps/details?id=com.napper).
See [BRAND_ASSETS.md](custom_components/napper/BRAND_ASSETS.md) for exact
source URLs, dimensions, and SHA-256 checksums.

## Independent implementation notice

No proprietary APK, mobile bundle, binaries, credentials, or user data are
included in this repository or its Git history.

The Python REST client and state derivation were independently implemented to
interoperate with the Napper mobile API. Development included static inspection
of a reference Android package and read-only protocol verification against a
personal account; it was not a clean-room implementation. No rights to any
Napper AB software, services, or APIs are granted by this project.

Account credentials and tokens are supplied by the user at runtime and are
never distributed. The MIT License does not grant rights to vendor services,
credentials, software, or trademarks. **Napper** is a trademark of **Napper
AB**; this community project is not affiliated with, associated with,
authorized by, or endorsed by Napper AB or Home Assistant.
