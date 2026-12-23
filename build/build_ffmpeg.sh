#!/usr/bin/env bash
# Build the FFmpeg that Dropshift and Grabbit carry: ffmpeg.exe, ffprobe.exe and their DLLs,
# with every native decoder, demuxer and filter, and only the encoders the two apps use.
#
#   bash build/build_ffmpeg.sh OUTPUT [WORK]
#
# Runs inside the MSYS2 UCRT64 environment Grabbit's bootstrap.ps1 creates (GCC, make, pkgconf);
# bootstrap.ps1 calls it. Nothing is installed in MSYS2: the libraries are unpacked in WORK
# (default: OUTPUT.work), which is deleted once the build is done. About 12 minutes.
#
# The same file is in both repositories. Raise the recipe number with every change here:
# bootstrap.ps1 rebuilds an FFmpeg made by another recipe.
set -euo pipefail

recipe=1
ffmpeg=9.1
ffmpeg_sha=1a4d394ae63d190a526cd052eb4415c156b5c5e2df37efab41a7de0b8fde2433
ffmpeg_url="https://ffmpeg.org/releases/ffmpeg-$ffmpeg.tar.xz"

# MSYS2's own builds, each one pinned: SHA-256, package, its source package, licence, use.
# All but NASM are linked in statically.
# MSYS2 deletes old versions in time. The build then stops at that package's download, and
# bootstrap.ps1 leaves the FFmpeg already there in place. Either put the same file, saved from an
# earlier build, in WORK/downloads (its SHA-256 is checked again), or move the line to the version
# MSYS2 has now, raise the recipe number, and test both apps again.
msys2=https://repo.msys2.org/mingw
packages="
e60cf678bedee3d6c9a9264f8dec5897520e5ff7e3ae80c2b90b2628c5f51d58 nasm-3.02-1 nasm BSD-2-Clause assembler, not shipped
10d3817153fc05832643ebc5da9aec940b4ae2d9dadb6643ac3c282985880434 libx264-0.165.r3222.b35605a-3 x264 GPL-2.0-or-later H.264 encoding
8ff6919dbb88ea26ce28d22fd81d6f0d6e200cf56a4dd81ffc2d33124fe98024 libvpx-1.17.0-1 libvpx BSD-3-Clause VP8 and VP9
7b8f176f9cc0431b52006861c0a2e083d73d4b47a73ab749755b5379ff673252 opus-1.6.1-1 opus BSD-3-Clause Opus
110a34239e8f122da15e041b2601e2f3c6d4c909d738bdf978700601e0f64449 libogg-1.3.6-1 libogg BSD-3-Clause Vorbis
d013d2c7489b175299f9ea8bd9b70cf456337943b0f13e6eb470beb6c3fc251f libvorbis-1.3.7-3 libvorbis BSD-3-Clause Vorbis
6bc4bf7d2f39a941a695b228818a8c846a53c43c20117e0707e08977b0dd0da9 lame-3.100-3 lame LGPL-2.0-or-later MP3 encoding
ccf26c6f29fd36f5692d57fd5e0fe3becec492e0b875fd5e04f47a9582eb8b37 dav1d-1.5.4-1 dav1d BSD-2-Clause AV1 decoding
34ff8396c403d484c8777ad49ad0fc06dfb94fadf6f14bcf84d50c45bc6fd17e libwebp-1.6.0-1 libwebp BSD-3-Clause WebP
5d6b5df6ca54db27a8d946da0aa560d25ae99b7d879d794e45dbe4aab7f0c8d0 libjxl-0.12.0-1 libjxl BSD-3-Clause JPEG XL decoding
4d2ed7c528c2323e1bf05921963181412b7a33eee1cde798fdd7e613f59b2ab3 highway-1.4.0-3 highway Apache-2.0-or-BSD-3-Clause JPEG XL
9cc89665496ea504751476eafba15c71c554aaf3004babc2004f7c07ffd60514 brotli-1.2.0-1 brotli MIT JPEG XL
144518cc80679f7bcc1d31b5dd7ec92e8737a1d8162014e30c8c1c181f47a156 lcms2-2.19.1-1 lcms2 MIT JPEG XL
ea6b8e7ee24d8674e719f1f0a1b3747a72158ab786dfc5392ccb9f8edd09582a libxml2-2.15.4-1 libxml2 MIT DASH streams
9a500f38c2b91808741c62fae746b3e9110b33a1ecf5c30fa0c66dbedddf7e16 libiconv-1.19-1 libiconv LGPL-2.1-or-later subtitle encodings
841401182976d2f9e17e5c0ebaac51f2a8014140ea53d67625e91c8fb3c85ea0 zlib-1.3.2-2 zlib Zlib compression
"
# Licence texts those two packages leave out: SHA-256, address, folder.
licences="
8267348d5af1262c11d1a08de2f5afc77457755f1ac658627dd9acf71011d615 https://raw.githubusercontent.com/webmproject/libvpx/v1.17.0/LICENSE libvpx
ec1815db59fcd302846df949d7424876cb2e2dc5ed1606c5fb0b36787b1cf43a https://raw.githubusercontent.com/xiph/vorbis/v1.3.7/COPYING libvorbis
"

fail() { echo "error: $*" >&2; exit 1; }

[ "${MSYSTEM:-}" = UCRT64 ] || fail 'run inside MSYS2 UCRT64 (MSYSTEM=UCRT64)'
[ $# -ge 1 ] || fail 'usage: build_ffmpeg.sh OUTPUT [WORK]'
out="$(cygpath -u "$1")"
work="$(cygpath -u "${2:-$1.work}")"
for tool in gcc make strip objdump pkgconf curl tar zstd xz; do
  command -v "$tool" >/dev/null || fail "$tool is missing from MSYS2 - run Grabbit's build/bootstrap.ps1 -Part msys2"
done

fetch() {  # url file sha256
  if ! echo "$3 *$2" | sha256sum -c --status 2>/dev/null; then
    echo ">> fetch $1"
    curl -L --fail --retry 3 --silent --show-error -o "$2" "$1" ||
      fail "$1 could not be downloaded. If its server no longer has this version, see the note above the package list"
    echo "$3 *$2" | sha256sum -c --status || { rm -f "$2"; fail "$1 is not the file this script expects (SHA-256)"; }
  fi
}

mkdir -p "$work/downloads"
cd "$work"
rm -rf deps obj stage
mkdir -p deps obj/src

fetch "$ffmpeg_url" "downloads/ffmpeg-$ffmpeg.tar.xz" "$ffmpeg_sha"
tar -xf "downloads/ffmpeg-$ffmpeg.tar.xz" -C obj/src --strip-components=1
while read -r sha package _; do
  [ -n "$sha" ] || continue
  file="mingw-w64-ucrt-x86_64-$package-any.pkg.tar.zst"
  fetch "$msys2/ucrt64/$file" "downloads/$file" "$sha"
  tar --zstd -xf "downloads/$file" -C deps --strip-components=1 --exclude='.[A-Z]*'
done <<<"$packages"
while read -r sha url name; do
  [ -n "$sha" ] || continue
  fetch "$url" "downloads/$name-licence" "$sha"
  mkdir -p "deps/share/licenses/$name"
  cp "downloads/$name-licence" "deps/share/licenses/$name/LICENSE"
done <<<"$licences"
[ ! -d /ucrt64/share/licenses/libwinpthread ] || cp -r /ucrt64/share/licenses/libwinpthread deps/share/licenses/

# Only the static libraries stay, with GCC's own beside them, so nothing but Windows' DLLs is needed.
find deps/lib -name '*.dll.a' -delete
cp /ucrt64/lib/lib{winpthread,pthread,stdc++}.a deps/lib/
# FFmpeg keeps its configure line and its source files' paths in the DLLs, so every path is relative:
# this folder's own would put the user's name in them. Its source is in obj/src for that reason too,
# the one place outside which configure turns its path into a full one.
# lcms2's fast_float plugin is GPL-3.0 and unused.
sed -i 's|^prefix *=.*|prefix=../deps|; s|=/ucrt64|=../deps|; s| -llcms2_fast_float||' deps/lib/pkgconfig/*.pc
# It is C++, which its .pc file does not say.
sed -i 's|^Libs.private:.*|Libs.private: -lm -lstdc++|' deps/lib/pkgconfig/libjxl_threads.pc
export PATH="$work/deps/bin:$PATH"
export PKG_CONFIG_LIBDIR=../deps/lib/pkgconfig PKG_CONFIG_PATH=

configure=(
  --prefix=/ffmpeg --arch=x86_64 --target-os=mingw32
  --enable-shared --disable-static --enable-gpl
  --disable-debug --disable-doc --disable-ffplay --disable-autodetect
  --enable-w32threads --enable-schannel --enable-d3d11va --enable-dxva2
  --enable-zlib --enable-iconv --enable-libxml2
  --enable-libx264 --enable-libvpx --enable-libopus --enable-libvorbis --enable-libmp3lame
  --enable-libdav1d --enable-libwebp --enable-libjxl '--disable-encoder=libjxl,libjxl_anim'
  --pkg-config=pkgconf '--pkg-config-flags=--static --dont-define-prefix'
  --extra-cflags=-I../deps/include '--extra-ldflags=-L../deps/lib -static-libgcc' --extra-libs=-liconv
)
cd obj
echo '>> configure'
src/configure "${configure[@]}" >configure.log || { tail -n 30 configure.log ffbuild/config.log >&2; fail 'configure failed'; }
echo ">> make ($(nproc) jobs)"
make -j"$(nproc)" >make.log 2>&1 || { tail -n 40 make.log >&2; fail 'the build failed'; }
make install DESTDIR=../stage >install.log 2>&1 || { tail -n 20 install.log >&2; fail 'make install failed'; }
cd ..

rm -rf "$out"
mkdir -p "$out"
cp stage/ffmpeg/bin/*.exe stage/ffmpeg/bin/*.dll "$out/"
strip --strip-unneeded "$out"/*.dll "$out"/*.exe
cp obj/src/COPYING.GPLv2 "$out/LICENSE.txt"

{
  echo "FFmpeg $ffmpeg for Dropshift and Grabbit, recipe $recipe"
  echo
  echo 'Built by build/build_ffmpeg.sh in https://github.com/blossqt/dropshift and'
  echo 'https://github.com/blossqt/grabbit. Licence: GPL-2.0-or-later (LICENSE.txt). FFmpeg is unmodified.'
  echo
  echo 'Source:'
  echo "  $ffmpeg_url"
  echo "  SHA-256 $ffmpeg_sha"
  echo
  echo 'Libraries linked in, from MSYS2 (their licences: LIBRARIES.txt):'
  while read -r sha package base licence use; do
    [ -n "$sha" ] && [ "$base" != nasm ] || continue
    version="${package#"${package%-*-*}"-}"
    echo "  ${package%-*-*} $version, $licence: $use"
    echo "    $msys2/ucrt64/mingw-w64-ucrt-x86_64-$package-any.pkg.tar.zst"
    echo "    SHA-256 $sha"
    echo "    source: $msys2/sources/mingw-w64-$base-$version.src.tar.zst"
  done <<<"$packages"
  echo
  echo "Compiler: $(gcc --version | sed -n 1p), whose runtime libraries are linked in"
  echo
  echo 'Configure line:'
  echo "  configure$(printf " '%s'" "${configure[@]}")"
} >"$out/BUILD.txt"

# The licence texts the packages carry; LAME's and x264's are the LGPL and the GPL.
(
  cd deps/share/licenses
  find . -type f ! -path './nasm/*' ! -name 'LICENSE-fast_float' | sort | while read -r file; do
    printf '\n======== %s ========\n\n' "${file#./}"
    cat "$file"
  done
) >"$out/LIBRARIES.txt"

echo '>> DLLs needed that are not its own (Windows only)'
needed="$(objdump -p "$out"/*.dll "$out"/*.exe | sed -n 's/.*DLL Name: //p' | sort -fu |
  grep -viE '^(av(codec|device|filter|format|util)|sw(resample|scale))-|^api-ms-win-')"
echo "$needed"
while read -r dll; do
  [ -e "$(cygpath -S)/$dll" ] || fail "$dll is not one of Windows' own"
done <<<"$needed"
# Whatever folder this ran in, its name must not be in what is published.
folder="$(cygpath -m "$work")"
if grep -rliaF -e "$folder" -e "${folder//\//\\}" -e "$work" "$out"; then fail 'the files above hold the path of the build folder'; fi
echo '>> result'
PATH="$(cygpath -S)" "$out/ffmpeg.exe" -hide_banner -version
ls -l "$out"

cd /
rm -rf "$work"
