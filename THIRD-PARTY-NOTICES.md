# Third-party software in Dropshift

| Component | Licence | Use |
|-----------|---------|-----|
| Qt 6 / PySide6 | LGPL-3.0 | windows, drawing, drag and drop |
| Qt Multimedia, with its own FFmpeg libraries | LGPL-3.0 | the video editor's player |
| Pillow | MIT-CMU (HPND) | pictures |
| pypdf | BSD-3-Clause | combining, splitting, rotating and compressing PDFs |
| pypdfium2 / PDFium | Apache-2.0 or BSD-3-Clause / BSD-3-Clause | rendering PDF pages, reading their text |
| pywin32 | PSF | Office automation, shell |
| FFmpeg 9.1 | GPL-2.0-or-later (a GPL build) | video, audio, subtitles and some pictures |

FFmpeg is not linked into Dropshift: it is a separate program in
`tools\ffmpeg\`, run as a command, with its licence in `tools\ffmpeg\LICENSE.txt`.
It is compiled from the unmodified release at
https://ffmpeg.org/releases/ffmpeg-9.1.tar.xz by `build/build_ffmpeg.sh` in this
repository.

Linked into it, from MSYS2's packages: x264 (GPL-2.0-or-later), libvpx, Opus,
Ogg, Vorbis, libwebp, libjxl and Highway (BSD-3-Clause), dav1d (BSD-2-Clause),
LAME (LGPL-2.0-or-later), libiconv (LGPL-2.1-or-later), libxml2, Brotli and
Little CMS (MIT), zlib (Zlib). Their licences are in
`tools\ffmpeg\LIBRARIES.txt`; `tools\ffmpeg\BUILD.txt` gives each one's
version, the address of its source and the configure line.

Microsoft Office and 7-Zip are used only if already installed, and are not
distributed with Dropshift.
