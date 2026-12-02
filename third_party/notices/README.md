# Debian source copyright notices

The exact-version Debian source `debian/copyright` records for issue #9 were
checked against Debian Sources and the installed notices in the exact CI image
artifact. Their source identities, official URLs and SHA-256 values remain in
`docs/source-license-evidence.json`. The source texts are preserved in artifact
15616619084 (run 46905219088) as the image copyright archives, avoiding a
second copy of 97 files in the repository. The candidate artifact SHA-256 is
`4ab9d6cb7ce0a0e782fea4e0a7046c6f27cb8ba4f9b6a67c1f7b77cf402b4c9d`.

For libxcrypt `1:4.4.38-1`, the exact source template, `LICENSING` and
`COPYING.LIB` remain tracked here because `debian/rules` generates the installed
notice by concatenating `debian/copyright.in` and `LICENSING`.

These files are third-party material, not licensed under the project's
PolyForm Small Business license. Each file's copyright/license terms remain
applicable. They are source evidence; the actual notices installed in an image
must still be checked in that image's notice archive.

## Source notice review findings

The verbatim notices in the exact CI artifact are not corrected in place. These
discrepancies need source-level interpretation; do not infer final per-file
terms from a scanner expression alone:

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

For libxcrypt `1:4.4.38-1`, the exact Debian `debian/rules` target
`execute_before_dh_installdocs` concatenates `debian/copyright.in` and
`LICENSING` to create the installed `debian/copyright`. The retained
`LICENSING` file is the exact versioned source input. Its SHA-256 is
`f9b48b0bc67a92b752780710aa774cf08b62ec2ebaa3f4aebd00069fba6effd2`.
The concatenation was byte-compared with `/usr/share/doc/libcrypt1/copyright`
from both audited images; both output hashes are
`5a5e7ca0e9f3f9679977e3a3e9ede45ad92885a3297ea78e766979f9866c5a16`.


The 97 source copyright files were SHA-256 verified against Debian Sources and
matched byte-for-byte to the installed app/database copyright archives for all
238 binary/image occurrences. The artifact is linked to its exact source and
image digests in the evidence ledger. If artifact retention expires, these
source files can be reacquired by the exact source/version URL and checked
against the retained hash before reuse.
