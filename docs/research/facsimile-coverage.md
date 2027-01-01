# Explicit image references in Brown IIP (#132, #133)

At text revision `0b7dc8358ccdfd0c9391f049da4839fbd91c26e5`, the authenticated
inventory contains 5,535 records after the standard test exclusion and seven
source repairs. The image revision `7856b92502170b4ebfc974c09df2ab78e39804ff`
has 802 JPEG paths in tree `8c5f4dc08cd31ed1fb8ae919c318206ffd5a67ab`.
Reproduce with the **Audit pinned IIP source** workflow and inspect
`iip-facsimile-audit.json`.

Among 6,738 facsimile graphics, 5,918 URLs are empty, 104 point to 103
unmatched filenames and 716 exactly match an image path in 583 records.
Those matches identify 715 distinct filenames. Both occurrences of
`hamm0049.jpg` belong to `hamm0049.xml`. No matched path is shared across
records. The remaining 87 image paths have no exact reference. A second
count using lxml XPath over graphic elements with a facsimile ancestor
reproduced the matched set and unmatched frequencies.

A source filename can disagree with the inscription identifier. For example,
`jeru0566.xml` references `jeru0565b.jpg`. Never derive a URL from a record ID.
The audit reads tree metadata only. It establishes neither ownership nor
permission to reproduce the images. The source-built browser uses this exact
intersection for #132. The audit workflow verifies it against the pinned
tree and XML. Of the 716 matched graphic occurrences, 94 carry an explicit
credit and role, 595 carry a description without an explicit credit and 27
have neither. The browser does not assign roles to unstructured descriptions.
