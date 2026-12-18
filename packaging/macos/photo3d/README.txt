quotemem-photo3d
================

Makes a 3D model of a place from the user's own photos and videos on a Mac: RealityKit's
Object Capture (PhotogrammetrySession) reconstructs a textured mesh as USDZ, and the program
converts it to one self-contained glTF 2.0 binary (GLB: positions, normals, texture
coordinates, triangle indices, one material per base colour with its JPEG texture embedded;
Y up, metres; no external files). Only system frameworks are used. Object Capture needs macOS
12 or later on a Mac that supports it (Apple silicon); the build targets macOS 13.5 like the
rest of the app.

Build (packaging/build_bundle.py does this for macos-arm64, into
QuoteMem.app/Contents/Resources/photo3d/quotemem-photo3d):

    swiftc -O -parse-as-library -target arm64-apple-macos13.5 -o quotemem-photo3d main.swift

Use:

    quotemem-photo3d --check
    quotemem-photo3d --probe FILE
    quotemem-photo3d --strip IN OUT
    quotemem-photo3d --input DIR --output OUT.glb [--detail preview|reduced|medium|full]
                     [--work DIR] [--no-object-masking]
    quotemem-photo3d --from-usdz MODEL.usdz --output OUT.glb [--detail ...]

DIR holds photos (JPEG, PNG, HEIC or HEIF) and/or videos (MOV, MP4 or M4V), together at least
10 photos and sharp video frames. HEIC photos are read as they are, so the depth and gravity an
iPhone stores in them reach the reconstruction; <photo>_gravity.txt files beside the photos are
kept with them. Videos are cut into frames at 2.5 per second (fewer when the videos are long,
at most 120 frames over all of them), at their shown orientation, at most 2048 pixels on a side,
as JPEG without metadata. A frame whose sharpness (variance of the Laplacian) is under 0.35 of
the median is dropped as blurred, and one that barely differs from the frame kept before it
(32x32 grey thumbnails, mean difference under 2%) as a repeat. The frames and links to the
photos go into a folder under the work folder; DIR itself is only read.

--detail defaults to reduced; preview and reduced keep textures at most 2048 pixels on a side,
medium and full at most 4096. --work is the folder for the frames and the intermediate USDZ
(default: the system temporary folder); the program removes what it made there.
--no-object-masking keeps the background, which suits a place better than an object on a
table. --from-usdz converts an existing USDZ only (Object Capture, Reality Composer and similar
exports; triangles, quads and polygons; one GLB material per distinct base colour texture or
colour). The GLB is written to a temporary file next to OUT.glb and renamed when complete; it
is at most 40 MiB.

--probe FILE prints one line and exits 0, or fails with invalid_input (exit 2):

    {"event":"probe","kind":"image","width":W,"height":H,"depth":bool,"gravity":bool,
     "gps":{"lat":x,"lon":y}|null}        (W and H as shown, after the EXIF orientation)
    {"event":"probe","kind":"video","duration_s":S,"width":W,"height":H}   (as shown)
    {"event":"probe","kind":"model"}       (a USDZ file holding a USD layer)

--strip IN OUT rewrites a photo (HEIC, HEIF, JPEG, PNG) or a video (MOV, MP4, M4V) at OUT
without its location, through a temporary file and a rename, and prints one line, exit 0:

    {"event":"stripped","kind":"image"|"video","bytes":N,"removed":["gps",...]}

A photo is copied without re-encoding: its GPS data, camera make, model and software, lens make,
model and serial numbers and capture dates go; the orientation, focal length and the depth or
disparity image stay. The Apple maker note keeps only the tags Object Capture uses: 8 (the
acceleration vector, gravity) and 74 (which of the phone's cameras, a small number). Its other
tags, among them identifiers (3 run time, 17 content id, 43 photo id), are overwritten with zeros
in place, so no image byte moves. "removed" lists the groups that were there: gps, camera,
lens_serial, datetime, maker_ids. A video is copied without re-encoding into the
same container: location items (QuickTime ISO 6709 keys, user-data ©xyz, 3GPP loci) and device
make, model and software go; "removed" lists gps and device. The written movie header is checked
for any remaining location before the rename. An unreadable file fails with invalid_input, a
failed rewrite with conversion_failed (exit 2).

Standard output is JSON lines, one event per line:

    {"event":"capability","supported":true,"reason":null,"os":"15.1"}    (--check; exit 0)
        reason: null, "macos_too_old" or "unsupported_hardware"
    {"event":"stage","stage":"extracting"}                               (only with videos)
    {"event":"frames","kept":N,"dropped_blur":N,"dropped_duplicate":N,"videos":N}
    {"event":"started","photos":N}        (photos plus kept frames)
    {"event":"progress","stage":"reconstructing","fraction":0.42,"eta_s":31.0}   (eta_s may be null)
    {"event":"stage","stage":"converting"}
    {"event":"warning","code":"photo_skipped"}
        also video_unreadable, photos_downsampled, stitching_incomplete, texture_missing
    {"event":"done","bytes":N,"triangles":N,"vertices":N,"seconds":S}    (exit 0)
    {"event":"failed","code":C,"message":"..."}
        C: invalid_input, too_few_photos, reconstruction_failed, insufficient_memory,
        conversion_failed, model_too_large (exit 2); unsupported (exit 3); cancelled (exit 130)

SIGTERM or SIGINT cancels the work and exits 130 at once. No output line names a photo, a video
or a path, and only --probe prints anything read from a file's metadata; standard error carries
at most a short diagnostic.
