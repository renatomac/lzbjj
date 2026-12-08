from io import BytesIO
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase
from django.contrib.auth import get_user_model
from django.urls import reverse
from PIL import Image

from crm.forms import MemberForm
from crm.models import Member
from crm.services.member_photos import prepare_photo, store_photo, delete_replaced_photo


def photo(fmt='PNG'):
    buffer = BytesIO()
    Image.new('RGB', (80, 60), 'blue').save(buffer, fmt)
    return SimpleUploadedFile('photo.' + fmt.lower(), buffer.getvalue(), 'image/' + fmt.lower())


class PhotoValidationTests(SimpleTestCase):
    @patch('crm.services.member_photos.get_bucket_name', return_value='test-bucket')
    @patch('crm.services.member_photos.get_s3_client')
    def test_replaced_profile_object_is_deleted_from_s3(self, client, bucket):
        delete_replaced_photo('member-photos/old.jpg')
        client.return_value.delete_object.assert_called_once_with(
            Bucket='test-bucket', Key='member-photos/old.jpg')

    def test_supported_formats_are_reencoded(self):
        for fmt in ('JPEG', 'PNG', 'WEBP'):
            with self.subTest(fmt=fmt):
                result = Image.open(BytesIO(prepare_photo(photo(fmt))))
                self.assertEqual(result.format, 'JPEG')
                self.assertFalse(result.getexif())

    def test_fake_image_rejected(self):
        with self.assertRaisesMessage(ValidationError, 'not a valid image'):
            prepare_photo(SimpleUploadedFile('fake.jpg', b'<script>test</script>', 'image/jpeg'))

    def test_oversized_upload_rejected(self):
        upload = photo()
        upload.size = 5 * 1024 * 1024 + 1
        with self.assertRaisesMessage(ValidationError, '5 MB'):
            prepare_photo(upload)

    def test_unsupported_format_and_pixel_count_rejected(self):
        with self.assertRaisesMessage(ValidationError, 'JPEG, PNG, or WebP'):
            prepare_photo(photo('GIF'))
        with patch('crm.services.member_photos.MAX_PIXELS', 100):
            with self.assertRaisesMessage(ValidationError, 'too many pixels'):
                prepare_photo(photo())

    @patch('crm.services.member_photos.get_bucket_name', return_value='test-bucket')
    @patch('crm.services.member_photos.get_s3_client')
    def test_storage_uses_separate_prefix_and_no_public_acl(self, client, bucket):
        key = store_photo(b'validated')
        self.assertTrue(key.startswith('member-photos/'))
        kwargs = client.return_value.put_object.call_args.kwargs
        self.assertNotIn('ACL', kwargs)
        self.assertEqual(kwargs['ContentType'], 'image/jpeg')


class PhotoEditorTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(username='photo-staff', is_staff=True)
        self.client.force_login(user)
        self.data = dict(first_name='Photo', last_name='Student', member_type='child',
            lifecycle_status='active', is_active='on', date_of_birth='2015-01-01',
            email='photo@example.com', address='123 Main St', city='Lake Zurich',
            state='IL', zip_code='60047', belt_selection='white|0',
            membership_start_date='2026-01-01', membership_end_date='2027-01-01')
        form = MemberForm(data=self.data)
        self.assertTrue(form.is_valid(), form.errors)
        self.member = form.save()
        self.member.photo = 'https://example.com/old.jpg'
        self.member.save()
        self.data.update({'contacts-TOTAL_FORMS': '0', 'contacts-INITIAL_FORMS': '0'})
        self.url = reverse('editMember', args=[self.member.pk])

    def test_editor_displays_existing_photo_and_picker(self):
        response = self.client.get(self.url)
        self.assertContains(response, 'https://example.com/old.jpg')
        self.assertContains(response, 'multipart/form-data')
        self.assertContains(response, 'Take a picture')
        self.assertNotContains(response, 'name="photo"')

    @patch('crm.views.geocode_member')
    @patch('crm.services.member_photos.store_photo', return_value='member-photos/new.jpg')
    @patch('crm.services.member_photos.delete_replaced_photo')
    def test_old_photo_deleted_only_after_replacement_commits(self, delete, store, geocode):
        self.member.profile_photo_key = 'member-photos/old.jpg'
        self.member.save()
        self.data['photo_upload'] = photo()
        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            response = self.client.post(self.url, self.data)
            self.assertEqual(response.status_code, 302)
            self.member.refresh_from_db()
            self.assertEqual(self.member.profile_photo_key, 'member-photos/new.jpg')
            delete.assert_not_called()
        self.assertEqual(len(callbacks), 1)
        delete.assert_called_once_with('member-photos/old.jpg')

    @patch('crm.aws_utils.get_signed_s3_url', return_value=None)
    @patch('crm.aws_utils.get_s3_client')
    @patch('crm.services.member_photos.store_photo', side_effect=OSError('offline'))
    @patch('crm.services.member_photos.delete_replaced_photo')
    def test_failed_replacement_never_deletes_old_photo(self, delete, store, client, signed):
        client.return_value.generate_presigned_url.return_value = 'https://example.com/old.jpg'
        self.member.profile_photo_key = 'member-photos/old.jpg'
        self.member.save()
        self.data['photo_upload'] = photo()
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(self.url, self.data)
        self.assertContains(response, 'photo could not be uploaded')
        delete.assert_not_called()
        self.member.refresh_from_db()
        self.assertEqual(self.member.profile_photo_key, 'member-photos/old.jpg')

    @patch('crm.services.member_photos.store_photo')
    def test_invalid_photo_never_uploaded(self, store):
        self.data['photo_upload'] = SimpleUploadedFile('bad.jpg', b'bad', 'image/jpeg')
        response = self.client.post(self.url, self.data)
        self.assertContains(response, 'not a valid image')
        store.assert_not_called()
        self.member.refresh_from_db()
        self.assertEqual(self.member.photo, 'https://example.com/old.jpg')

    @patch('crm.services.member_photos.store_photo', side_effect=OSError('offline'))
    def test_storage_failure_keeps_existing_record(self, store):
        self.data.update(first_name='Changed', photo_upload=photo())
        response = self.client.post(self.url, self.data)
        self.assertContains(response, 'photo could not be uploaded')
        self.member.refresh_from_db()
        self.assertEqual(self.member.first_name, 'Photo')
        self.assertEqual(self.member.profile_photo_key, '')

    @patch('crm.views.geocode_member')
    @patch('crm.services.member_photos.store_photo', return_value='member-photos/new.jpg')
    def test_valid_photo_saved_without_touching_biometrics(self, store, geocode):
        self.member.face_image_s3_key = 'legacy-face.jpg'
        self.member.save()
        self.data['photo_upload'] = photo()
        response = self.client.post(self.url, self.data)
        self.assertEqual(response.status_code, 302)
        self.member.refresh_from_db()
        self.assertEqual(self.member.profile_photo_key, 'member-photos/new.jpg')
        self.assertEqual(self.member.face_image_s3_key, 'legacy-face.jpg')

    @patch('crm.views.geocode_member')
    def test_no_upload_preserves_photo(self, geocode):
        self.assertEqual(self.client.post(self.url, self.data).status_code, 302)
        self.member.refresh_from_db()
        self.assertEqual(self.member.photo, 'https://example.com/old.jpg')
