# Member profile photos

The member editor now accepts a device upload or camera capture. Clicking the photo
or fallback avatar opens a keyboard-accessible dialog. A preview is local until the
profile is saved. Camera access requires HTTPS (or localhost) and browser permission.
Closing the dialog stops the camera. Invalid submissions require reselecting the file.

The browser provides early feedback; the server is authoritative. It accepts still
JPEG, PNG, and WebP images up to 5 MiB and 25 million pixels. Pillow decodes and
verifies the actual contents, applies orientation, resizes to at most 1200 pixels
per side, and re-encodes as JPEG without source metadata. GIF, SVG, HEIC, animation,
damaged files, and oversized files are rejected with field errors.

## Storage and deployment

Use the existing Amazon S3 account. New objects use random keys under
`member-photos/`, separate from biometric enrollment. The database stores the key;
profile URLs are signed for 15 minutes. Existing photo URLs and face-enrollment
images remain available as fallbacks until a new profile photo is saved. Saving a
profile photo does not enroll or modify a Rekognition face.

Before deploying:

1. Install the updated requirements (Pillow) and run `python manage.py migrate`.
2. Keep S3 Block Public Access enabled and confirm the bucket policy does not grant
   public reads. The application does not change the bucket policy.
3. Ensure the application's AWS identity can put, get, and delete objects under
   `member-photos/`. Uploads request AES256 server-side encryption.
4. Move existing hard-coded AWS credentials out of settings into environment-based
   configuration and rotate them. Do not put credentials into source control.
5. Use HTTPS and test camera permission granted/denied on target mobile devices.
6. Configure the reverse proxy's request limit to allow a 5 MiB image plus form
   overhead; a lower proxy limit will reject the request before Django can show
   its image-specific error.

Replaced profile objects are deleted after the database transaction commits;
legacy face images are never removed by this workflow. Failed cleanup is logged.
S3 and database writes cannot share a transaction: a database failure after a
successful upload can leave an unreferenced object, so periodic orphan cleanup
may be needed. If bucket versioning is enabled, account for noncurrent versions
in the bucket's retention policy.

Google Drive would add another authorization and sharing integration without
helping this workflow. If PA means PythonAnywhere, hosting media there is possible,
but S3 keeps image storage independent of application deployments and is already
integrated here. Live AWS permissions and bucket policies were not changed or
verified by the automated tests, which mock storage calls.
