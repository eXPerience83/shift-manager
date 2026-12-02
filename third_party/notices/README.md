# Debian source copyright notices

These exact-version Debian source `debian/copyright` records and libxcrypt's
source notice files were retrieved for the package identities in issue #9.
The 97 `debian/copyright` files were checked against the exact SHA-256 values
returned by Debian Sources. Source package and version are encoded in each
path. libxcrypt has no generated `debian/copyright` in the source; its
`debian/copyright.in` and upstream `COPYING.LIB` are retained instead.

These files are third-party material, not licensed under the project's
PolyForm Small Business license. Each file's copyright/license terms remain
applicable. They are source evidence; the actual notices installed in an image
must still be checked in that image's notice archive.

## Source notice review findings

The retained copyright files are verbatim evidence and are intentionally not
corrected in place. These discrepancies need source-level interpretation; do
not infer final per-file terms from a scanner expression alone:

- `debian/gzip/1.13-1+deb13u1/debian/copyright`, `License:
  GFDL-1.3+-no-invariant` (lines 42–50) points to
  `/usr/share/common-licenses/GFDL-3`. The Debian common-license path for the
  GFDL 1.3 text is `/usr/share/common-licenses/GFDL-1.3`.
- `debian/tar/1.35+dfsg-3.1/debian/copyright` first assigns `gnu/parse-datetime-gen.h`
  and `gnu/parse-datetime.c` GPL-3+ with the Bison exception (lines 27–57),
  then a later `Files: gnu/parse-datetime*` stanza at line 118 assigns LGPL-2.1+
  (lines 156–175). DEP-5 says the last matching Files stanza applies, so the later
  stanza controls these two files unless the source maintainer clarifies or
  corrects the record. Retain the ambiguity as an evidence issue pending that
  clarification; it is not an incompatibility finding.

The DEP-5 precedence rule is documented at
<https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/>. These
observations do not alter the source files or their recorded hashes.
