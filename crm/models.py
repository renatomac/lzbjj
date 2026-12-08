from django.db import models, transaction
from django.contrib.auth.models import AbstractUser, Group, Permission, User
from django.utils.translation import gettext_lazy as _
from django.utils import timezone
from django.conf import settings
from django.core.exceptions import ValidationError
from django.apps import apps
from django.db.models import Q
from django.db import models
from multiselectfield import MultiSelectField
from django.core.validators import MaxValueValidator, MinValueValidator
from phonenumber_field.modelfields import PhoneNumberField
import enum
from localflavor.us.models import USStateField
from functools import cached_property
import hashlib
from datetime import date, datetime


# Create your models here.


class UserRole(enum.Enum):
    ADMIN = "admin"
    COACH = "coach"
    STAFF = "staff"
    MEMBER = "member"
    RESPONSIBLE = "responsible"

class BeltRank(models.TextChoices):
    WHITE = 'white', 'White'
    GRAY_WHITE = 'gray-white', 'Gray / White'
    GRAY = 'gray', 'Gray'
    GRAY_BLACK = 'gray-black', 'Gray / Black'
    YELLOW_WHITE = 'yellow-white', 'Yellow / White'
    YELLOW = 'yellow', 'Yellow'
    YELLOW_BLACK = 'yellow-black', 'Yellow / Black'
    ORANGE_WHITE = 'orange-white', 'Orange / White'
    ORANGE = 'orange', 'Orange'
    ORANGE_BLACK = 'orange-black', 'Orange / Black'
    GREEN_WHITE = 'green-white', 'Green / White'
    GREEN = 'green', 'Green'
    GREEN_BLACK = 'green-black', 'Green / Black'
    BLUE = 'blue', 'Blue'
    PURPLE = 'purple', 'Purple'
    BROWN = 'brown', 'Brown'
    BLACK = 'black', 'Black'


ADULT_BELT_ORDER = [
    BeltRank.WHITE,
    BeltRank.BLUE,
    BeltRank.PURPLE,
    BeltRank.BROWN,
    BeltRank.BLACK,
]

KID_BELT_ORDER = [
    BeltRank.WHITE,
    BeltRank.GRAY_WHITE,
    BeltRank.GRAY,
    BeltRank.GRAY_BLACK,
    BeltRank.YELLOW_WHITE,
    BeltRank.YELLOW,
    BeltRank.YELLOW_BLACK,
    BeltRank.ORANGE_WHITE,
    BeltRank.ORANGE,
    BeltRank.ORANGE_BLACK,
    BeltRank.GREEN_WHITE,
    BeltRank.GREEN,
    BeltRank.GREEN_BLACK,
]

class User(AbstractUser):
    email = models.EmailField(unique=True, blank=False, null=False)
    is_coach = models.BooleanField(
        _("coach status"),
        default=False,
        help_text=_("Designates whether the user is a coach."),
    )

    is_staff = models.BooleanField(
        _("staff status"),
        default=False,
        help_text=_("Designates whether the user is a staff."),
    )

    groups = models.ManyToManyField(
        Group,
        related_name="crm_users",
        blank=True,
        help_text=_("The groups this user belongs to."),
        verbose_name=_("groups"),
    )

    user_permissions = models.ManyToManyField(
        Permission,
        related_name="crm_user_permissions",
        blank=True,
        help_text=_("Specific permissions for this user."),
        verbose_name=_("user permissions"),
    )

    must_change_password = models.BooleanField(
        _("must change password"),
        default=False,
        help_text=_(
            "Designates whether the user must change their password before "
            "accessing the system (e.g. on their first login)."
        ),
    )

    def __str__(self):
        return self.username

class Contact(models.Model):
    CONTACT_TYPES = [
        ('responsible', 'Responsible'),
        ('emergency', 'Emergency Contact'),
    ]

    RELATIONSHIP_TYPES = [
        ('spouse', 'Spouse'),
        ('parent', 'Parent'),
        ('guardian', 'Guardian'),
        ('sibling', 'Sibling'),
        ('child', 'Child'),
        ('friend', 'Friend'),
    ]

    member = models.ForeignKey("Member", related_name='contacts', on_delete=models.CASCADE)
    name = models.CharField(max_length=100)
    phone = models.CharField(max_length=20, blank=True, null=True)
    email = models.EmailField(blank=True, null=True, db_index=True)
    relationship = models.CharField(max_length=50, choices=RELATIONSHIP_TYPES, default='parent')
    contact_type = models.CharField(max_length=20, choices=CONTACT_TYPES, default='responsible')

    def __str__(self):
        return f"{self.name} ({self.get_contact_type_display()})"


class Member(models.Model):
    class PaymentMethod(models.TextChoices):
        CREDIT_CARD = 'credit_card', 'Credit card (Authorize.Net)'
        CASH = 'cash', 'Cash'
        CHECK = 'check', 'Check'
        ZELLE = 'zelle', 'Zelle'
        BANK_TRANSFER = 'bank_transfer', 'Bank transfer'
        OTHER = 'other', 'Other manual payment'

    membership_payment_method = models.CharField(
        max_length=30, choices=PaymentMethod.choices, default=PaymentMethod.CREDIT_CARD)
    TRANSITIONING = "transition"  # Fits the existing 10-character database column.
    class LifecycleStatus(models.TextChoices):
        LEAD = "lead", "Lead"
        TRIAL = "trial", "Trial"
        ACTIVE = "active", "Active"
        INACTIVE = "inactive", "Inactive"

    GENDER = [
        ('male', 'Male'),
        ('female', 'Female'),
    ]

    MEMBER_TYPE = [
        ('adult', 'Adult'),
        ('child', 'Child'),
        (TRANSITIONING, 'Transitioning'),
    ]

    #user = models.ForeignKey( settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="members" )
    user = models.OneToOneField(
        "User",
        on_delete=models.CASCADE,
        related_name="member",
        null=True,
        blank=True,
    )
    member_type = models.CharField(max_length=10,choices=MEMBER_TYPE, default='adult' )
    is_active = models.BooleanField(default=True)
    lifecycle_status = models.CharField(
        max_length=10,
        choices=LifecycleStatus.choices,
        default=LifecycleStatus.ACTIVE,
        db_index=True,
    )

    first_name = models.CharField(max_length=150)
    last_name = models.CharField(max_length=150)
    email = models.EmailField(blank=True, null=True)
    authorize_customer_profile_id = models.CharField(max_length=64, blank=True, default="", db_index=True)

    gender = models.CharField(max_length=20, choices = GENDER, null=True, blank=True)
    date_of_birth = models.DateField()
    join_date = models.DateTimeField(auto_now_add=True)

    phone = PhoneNumberField(region='US', blank=True, null=True)
    address = models.CharField(max_length=255)
    city = models.CharField(max_length=64)
    state = USStateField(blank=True, null=True, default='IL')
    zip_code = models.CharField(max_length=10)
    latitude = models.FloatField(null=True, blank=True)
    longitude = models.FloatField(null=True, blank=True)

    belt_rank = models.CharField(max_length=50, choices=BeltRank.choices, default=BeltRank.WHITE)
    stripes = models.SmallIntegerField(validators=[MinValueValidator(0), MaxValueValidator(12)], default=0)
    current_belt_started_on = models.DateField(null=True, blank=True, help_text="Verified date the current belt was awarded; do not use enrollment date for transferred students.")
    ibjjf_rank_registered_on = models.DateField(null=True, blank=True, help_text="IBJJF registration date for the CURRENT belt. Clear/update when the belt changes.")
    photo = models.URLField(max_length=1000, null=True, blank=True)
    profile_photo_key = models.CharField(max_length=255, blank=True, default='')
    face_image_s3_key = models.CharField(max_length=255, null=True, blank=True)
    rekognition_face_id = models.CharField(max_length=128, null=True, blank=True)

    # Membership Info
    membership_start_date = models.DateField(null=True, blank=True)
    membership_end_date = models.DateField(null=True, blank=True)
    plan = models.ForeignKey("Plan", on_delete=models.PROTECT, related_name="members", null=True, blank=True)
    trial_started_on = models.DateField(null=True, blank=True)
    trial_expires_on = models.DateField(null=True, blank=True)
    trial_extension_used = models.BooleanField(default=False)
    trial_expired_notified = models.BooleanField(default=False)

    notes = models.TextField(null=True, blank=True)
    timestamp = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.first_name} {self.last_name} ({self.belt_rank})"

    @transaction.atomic
    def save(self, *args, **kwargs):
        if self.pk:
            previous = type(self).objects.filter(pk=self.pk).values('belt_rank').first()
            if previous and previous['belt_rank'] != self.belt_rank:
                self.ibjjf_rank_registered_on = None
                self.current_belt_started_on = None
                if kwargs.get('update_fields') is not None:
                    kwargs['update_fields'] = set(kwargs['update_fields']) | {
                        'ibjjf_rank_registered_on', 'current_belt_started_on'}
        if self.lifecycle_status == self.LifecycleStatus.INACTIVE:
            self.is_active = False
        elif self.is_active is False:
            self.lifecycle_status = self.LifecycleStatus.INACTIVE
        super().save(*args, **kwargs)
    
    def get_photo_url(self):
        """
        Returns a fresh signed S3 URL if S3 key exists, otherwise returns stored photo URL.
        This ensures the photo always remains accessible even after signed URLs expire.
        """
        if self.profile_photo_key:
            try:
                from .aws_utils import get_s3_client, get_bucket_name
                return get_s3_client().generate_presigned_url(
                    'get_object', Params={'Bucket': get_bucket_name(), 'Key': self.profile_photo_key},
                    ExpiresIn=900)
            except Exception:
                return None
        if self.face_image_s3_key:
            try:
                from .aws_utils import get_signed_s3_url
                return get_signed_s3_url(self.face_image_s3_key)
            except Exception:
                # Fallback to stored photo URL if signing fails
                pass
        return self.photo

    @property
    def photo_url(self):
        """Template-friendly alias for the member's photo URL."""
        return self.get_photo_url()
    
    def required_waiver_type(self):
        """
        Returns the waiver type this member must sign
        based on their member_type.
        """
        return (
            WaiverSignature.MINOR
            if self.member_type == "child" or (
                self.member_type == self.TRANSITIONING and self.age is not None and self.age < 18
            )
            else WaiverSignature.ADULT
        )
    
    
        
    def clean(self):
        super().clean()

        # 🚨 Prevent reverse relationship access before object is saved
        if not self.pk:
            return

        # ----------------------------
        # 1) CHILD MEMBER VALIDATION
        # ----------------------------
        if self.member_type == 'child' or (
            self.member_type == self.TRANSITIONING and self.age is not None and self.age < 18
        ):
            has_responsible_contact_email = self.contacts.filter(
                contact_type='responsible',
                email__isnull=False
            ).exclude(email='').exists()

            has_user_email = bool(self.user and self.user.email)
            has_member_email = bool(self.email)

            if not (has_responsible_contact_email or has_user_email or has_member_email):
                raise ValidationError(
                    "A responsible contact email or linked user/member email is required for child members."
                )

        # ----------------------------
        # 2) ADULT MEMBER VALIDATION
        # ----------------------------
        if self.member_type == 'adult' or (
            self.member_type == self.TRANSITIONING and self.age is not None and self.age >= 18
        ):
            has_user_email = bool(self.user and self.user.email)
            has_member_email = bool(self.email)

            if not (has_user_email or has_member_email):
                raise ValidationError(
                    "Adult members must have either a linked user email or a member email."
                )

        # ----------------------------
        # 3) DATE OF BIRTH VALIDATION
        # ----------------------------
        if self.date_of_birth and self.date_of_birth > timezone.localdate():
            raise ValidationError("Date of birth cannot be in the future.")

    
    @property
    def has_valid_waiver(self):
        return self.waivers.filter(
            agreed=True,
            is_void=False,
            participant_type=self.required_waiver_type(),
            waiver_version__waiver_type=self.required_waiver_type(),
        ).exists()
    
    @property
    def has_latest_waiver(self):
        latest_version = (
            WaiverVersion.objects
            .filter(is_active=True, waiver_type=self.required_waiver_type(),
                    effective_date__lte=timezone.localdate())
            .order_by("-effective_date", "-created_at")
            .first()
        )

        if not latest_version:
            return False

        return self.waivers.filter(
            waiver_version=latest_version,
            agreed=True,
            is_void=False,
            participant_type=self.required_waiver_type(),
        ).exists()

    @property
    def age(self):
        """Return the member's age in years."""
        if not self.date_of_birth:
            return None  # or 0 if you prefer

        today = timezone.localdate()
        years = today.year - self.date_of_birth.year

        # Subtract one if birthday hasn't happened yet this year
        if (today.month, today.day) < (self.date_of_birth.month, self.date_of_birth.day):
            years -= 1

        return years

    @property
    def age_with_months(self):
        """
        Return the member's age as a string, e.g., '12 years, 3 months'.
        Works for adults and kids.
        """
        if not self.date_of_birth:
            return None

        today = date.today()
        years = today.year - self.date_of_birth.year
        months = today.month - self.date_of_birth.month
        days = today.day - self.date_of_birth.day

        if days < 0:
            months -= 1
        if months < 0:
            years -= 1
            months += 12

        if years > 0:
            return f"{years} year{'s' if years != 1 else ''}, {months} month{'s' if months != 1 else ''}"
        else:
            return f"{months} month{'s' if months != 1 else ''}"
        

    @property
    def primary_email(self) -> str | None:
        """
        Returns the best email to contact about this member:
        Priority:
          1) Linked User email (if present)
          2) Responsible contact email (first one with email)
          3) Member.email (if set)
        """
        # 1) If member has a linked user with email, prefer it
        if self.user and getattr(self.user, "email", None):
            return self.user.email

        # 2) Try responsible contact email
        responsible = self.contacts.filter(
            Q(contact_type='responsible') & Q(email__isnull=False) & ~Q(email__exact='')
        ).first()
        if responsible:
            return responsible.email

        # 3) Fallback to member.email
        if getattr(self, "email", None):
            return self.email

        return None
    
    @property
    def is_child_for_belt_promotion(self):
        """
        Determines if a member should use the kid belt promotion hierarchy.
        Returns True for members under 16 years old.
        """
        return self.age is not None and self.age < 16
    
    def sync_future_sessions(self, *, deactivated=False):
        """
        Ensure this member is enrolled ONLY in the future sessions
        they are allowed to attend based on member_type and membership dates.
        """
        today = timezone.localdate()
        # Trial visitors are automatically listed only during the free-trial period.
        visitor_until = self.trial_expires_on if not self.plan_id else None

        if not self.is_active:
            attendance = SessionAttendance.objects.filter(
                member=self,
                session__date__gte=today,
            )
            if not deactivated:
                attendance = attendance.filter(is_automatic=True, present=False)
            removed = attendance.delete()[0]
            return {"added": 0, "removed": removed}

        # Determine allowed class types
        if self.member_type == "child":
            allowed_types = ["kids", "open"]
        elif self.member_type == self.TRANSITIONING:
            allowed_types = ["kids", "adult", "open"]
        else:
            allowed_types = ["adult", "open"]

        with transaction.atomic():
            # Remove invalid future attendance
            future_attendance = SessionAttendance.objects.filter(
                member=self,
                is_automatic=True,
                present=False,
                session__date__gte=today,
            )

            valid_attendance = future_attendance.filter(
                session__class_template__type__in=allowed_types,
                session__is_canceled=False,
            )
            if self.membership_start_date:
                valid_attendance = valid_attendance.filter(session__date__gte=self.membership_start_date)
            if self.membership_end_date:
                valid_attendance = valid_attendance.filter(session__date__lte=self.membership_end_date)
            if visitor_until:
                valid_attendance = valid_attendance.filter(session__date__lt=visitor_until)
            elif self.trial_expires_on and not self.plan_id:
                valid_attendance = valid_attendance.filter(session__date__lt=self.trial_expires_on)
            valid_ids = list(valid_attendance.values_list("pk", flat=True))
            removed_count = future_attendance.exclude(pk__in=valid_ids).delete()[0]

            # Add missing attendance
            allowed_sessions = ClassSession.objects.filter(
                class_template__type__in=allowed_types,
                date__gte=today,
                is_canceled=False,
            )

            if self.membership_start_date:
                allowed_sessions = allowed_sessions.filter(
                    date__gte=self.membership_start_date
                )

            if self.membership_end_date:
                allowed_sessions = allowed_sessions.filter(
                    date__lte=self.membership_end_date
                )
            if visitor_until:
                allowed_sessions = allowed_sessions.filter(date__lt=visitor_until)
            elif self.trial_expires_on and not self.plan_id:
                allowed_sessions = allowed_sessions.filter(date__lt=self.trial_expires_on)

            created_count = 0
            for session in allowed_sessions:
                _, created = SessionAttendance.objects.get_or_create(
                    session=session,
                    member=self,
                    defaults={"present": False, "is_automatic": True},
                )
                if created:
                    created_count += 1

        return {
            "added": created_count,
            "removed": removed_count,
        }


class Staff(models.Model):
    GENDER = [
        ('male', 'Male'),
        ('female', 'Female'),
    ]

    user = models.OneToOneField(
        "User",
        on_delete=models.CASCADE,
        related_name="staff",
    )
    member_profile = models.OneToOneField(
        "Member",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="staff_profile",
        help_text="Optional link if staff also trains as a member"
    )

    is_active = models.BooleanField(default=True)
    first_name = models.CharField(max_length=150)
    last_name = models.CharField(max_length=150)
    role = models.CharField(max_length=120)  # e.g., Instructor, Assistant
    gender = models.CharField(max_length=20, choices=GENDER, null=True, blank=True)
    address = models.CharField(max_length=200, null=True, blank=True)
    city = models.CharField(max_length=100, null=True, blank=True)
    state = models.CharField(max_length=50, null=True, blank=True)
    zip_code = models.CharField(max_length=10, null=True, blank=True)
    date_of_birth = models.DateField(null=True, blank=True)
    join_date = models.DateField()
    photo = models.CharField(max_length=200, null=True, blank=True)

    # Optional belt info if staff doesn't have a member profile
    belt_rank = models.CharField(max_length=50, choices=BeltRank.choices, default=BeltRank.WHITE)
    stripes = models.SmallIntegerField(validators=[MinValueValidator(0), MaxValueValidator(12)], default=0)

    def __str__(self):
        if self.user:
            return f"{self.first_name} {self.last_name}"
        return f"Staff #{self.id} ({self.role})"

    @property
    def age(self):
        """Return the staff's age in years."""
        dob = self.effective_date_of_birth
        if not dob:
            return None

        today = timezone.localdate()
        years = today.year - dob.year
        if (today.month, today.day) < (dob.month, dob.day):
            years -= 1
        return years

    @property
    def age_with_months(self):
        """Return age as 'X years, Y months'."""
        dob = self.date_of_birth or (self.member_profile.date_of_birth if self.member_profile else None)
        if not dob:
            return None

        today = date.today()
        years = today.year - dob.year
        months = today.month - dob.month
        days = today.day - dob.day

        if days < 0:
            months -= 1
        if months < 0:
            years -= 1
            months += 12

        if years > 0:
            return f"{years} year{'s' if years != 1 else ''}, {months} month{'s' if months != 1 else ''}"
        else:
            return f"{months} month{'s' if months != 1 else ''}"

    # Linked members are the source of truth for personal information.
    # Unlinked staff continue using their independent staff fields.
    @property
    def effective_first_name(self):
        return getattr(self.member_profile, "first_name") if self.member_profile_id else self.first_name

    @property
    def effective_last_name(self):
        return getattr(self.member_profile, "last_name") if self.member_profile_id else self.last_name

    @property
    def effective_gender(self):
        return getattr(self.member_profile, "gender") if self.member_profile_id else self.gender

    @property
    def effective_address(self):
        return getattr(self.member_profile, "address") if self.member_profile_id else self.address

    @property
    def effective_city(self):
        return getattr(self.member_profile, "city") if self.member_profile_id else self.city

    @property
    def effective_state(self):
        return getattr(self.member_profile, "state") if self.member_profile_id else self.state

    @property
    def effective_zip_code(self):
        return getattr(self.member_profile, "zip_code") if self.member_profile_id else self.zip_code

    @property
    def effective_date_of_birth(self):
        return getattr(self.member_profile, "date_of_birth") if self.member_profile_id else self.date_of_birth

    @property
    def effective_photo(self):
        return getattr(self.member_profile, "photo") if self.member_profile_id else self.photo

    @property
    def effective_email(self):
        if self.member_profile_id:
            return self.member_profile.email or (self.member_profile.user.email if self.member_profile.user_id else "")
        return self.user.email if self.user_id else ""

    @property
    def effective_phone(self):
        return self.member_profile.phone if self.member_profile_id else None

    @property
    def effective_gender_display(self):
        if self.member_profile_id:
            return self.member_profile.get_gender_display()
        return self.get_gender_display()

    @property
    def effective_belt_rank(self):
        """Return belt rank from member profile if available, else staff field."""
        if self.member_profile:
            return self.member_profile.belt_rank
        return self.belt_rank

    @property
    def effective_stripes(self):
        """Return stripes from member profile if available, else staff field."""
        if self.member_profile:
            return self.member_profile.stripes
        return self.stripes


class Plan(models.Model):
    name = models.CharField(max_length=255)
    description = models.TextField(max_length=5000)
    enroll_price = models.DecimalField(max_digits=5, decimal_places=2)
    membership_price = models.DecimalField(max_digits=5, decimal_places=2)
    duration_months = models.IntegerField(null=False)
    timestamp = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.name} ({self.duration_months} months)"

    def to_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "enroll_price": float(self.enroll_price),
            "membership_price": float(self.membership_price),
            "duration_months": self.duration_months,
            "timestamp": self.timestamp.isoformat() if self.timestamp else None,
        }

class Membership(models.Model):
    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name="membership_profile",
    )
    plan = models.ForeignKey("Plan", on_delete=models.PROTECT, related_name="plan_id")
    start_date = models.DateTimeField(auto_now_add=False)
    end_date = models.DateTimeField(auto_now_add=False)
    timestamp = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.id}: {self.username} - {self.plan} - {self.start_date} - {self.end_date}"





class Payment(models.Model):
    member = models.ForeignKey('Member', on_delete=models.PROTECT, null=True, blank=True,
                              related_name='manual_payments')
    received_by = models.ForeignKey('User', on_delete=models.PROTECT, null=True, blank=True,
                                   related_name='received_payments')
    recorded_by = models.ForeignKey('User', on_delete=models.PROTECT, null=True, blank=True,
                                   related_name='recorded_payments')
    confirmation_key = models.UUIDField(null=True, blank=True, unique=True, editable=False)
    user = models.ForeignKey(
        "User",
        on_delete=models.CASCADE,
        related_name="payments",   # a user can have many payments
        null=True,
        blank=True,
    )

    amount = models.DecimalField(max_digits=10, decimal_places=2)
    payment_date = models.DateField()
    payment_method = models.CharField(max_length=50)
    status = models.CharField(max_length=50, default="paid")
    timestamp = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Payment #{self.id} - {self.amount} by {self.user}"

    def to_dict(self):
        return {
            "id": self.id,
            "user_id": self.user_id,
            "member_id": self.member_id,
            "received_by_id": self.received_by_id,
            "recorded_by_id": self.recorded_by_id,
            "amount": float(self.amount),
            "payment_date": self.payment_date.isoformat(),
            "payment_method": self.payment_method,
            "status": self.status,
            "timestamp": self.timestamp.isoformat(),
        }


class Transaction(models.Model):
    """External payment identity with the latest Authorize.Net state."""

    STATUS_CHOICES = [
        ("settled", "Settled"), ("failed", "Failed"), ("refunded", "Refunded"),
        ("voided", "Voided"), ("pending", "Pending"), ("unknown", "Unknown"),
    ]

    MATCH_STATUS_CHOICES = [
        ("matched", "Matched"),
        ("needs_review", "Needs Review"),
        ("unmatched", "Unmatched"),
    ]

    MATCHED_BY_CHOICES = [
        ("", "N/A"),
        ("invoice", "Invoice / Profile Reference"),
        ("name_match", "Cardholder Name Match"),
        ("payer_link", "Linked Payer"),
        ("heuristic", "Name + Amount Heuristic"),
        ("manual", "Manual"),
    ]

    member = models.ForeignKey("Member", on_delete=models.SET_NULL, null=True, blank=True, related_name="authorize_transactions")
    transaction_id = models.CharField(max_length=32, unique=True, db_index=True)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    status = models.CharField(max_length=32, choices=STATUS_CHOICES, default="unknown", db_index=True)
    payment_method = models.CharField(max_length=50, default="authorize_net")
    subscription_id = models.CharField(max_length=64, blank=True, default="", db_index=True)
    response_code = models.CharField(max_length=16, blank=True, default="")
    customer_profile_id = models.CharField(max_length=64, blank=True, default="", db_index=True)
    invoice_number = models.CharField(max_length=64, blank=True, default="", db_index=True)
    # Cardholder / billing name from Authorize.Net's billTo block. Often the payer
    # (e.g. a parent), not the student the payment is for.
    cardholder_first_name = models.CharField(max_length=150, blank=True, default="")
    cardholder_last_name = models.CharField(max_length=150, blank=True, default="")
    match_status = models.CharField(max_length=20, choices=MATCH_STATUS_CHOICES, default="unmatched", db_index=True)
    matched_by = models.CharField(max_length=20, choices=MATCHED_BY_CHOICES, blank=True, default="")
    processed_at = models.DateTimeField(null=True, blank=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    raw_response = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-processed_at", "-created_at"]
        indexes = [
            models.Index(fields=["status", "processed_at"]),
            models.Index(fields=["member", "processed_at"]),
            models.Index(fields=["match_status", "processed_at"]),
        ]

    def __str__(self):
        return f"Authorize.Net transaction {self.transaction_id}"

    @property
    def cardholder_name(self):
        name = f"{self.cardholder_first_name} {self.cardholder_last_name}".strip()
        return name or "Unknown"

    @property
    def is_split(self):
        """True if this transaction pays for more than one member (e.g. siblings on one card)."""
        return len(self.allocations.all()) > 1


class TransactionAllocation(models.Model):
    """Splits a single gateway transaction's amount across multiple members."""

    transaction = models.ForeignKey("Transaction", on_delete=models.CASCADE, related_name="allocations")
    member = models.ForeignKey("Member", on_delete=models.CASCADE, related_name="transaction_allocations")
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("transaction", "member")
        ordering = ["member__last_name", "member__first_name"]

    def __str__(self):
        return f"{self.transaction.transaction_id}: ${self.amount} -> {self.member}"


class PayerLink(models.Model):
    """Remembers that a cardholder name (often a parent) pays for a given member.

    Created automatically when staff manually resolve an unmatched transaction,
    so future payments from the same cardholder auto-match to the same member.
    """

    first_name = models.CharField(max_length=150)
    last_name = models.CharField(max_length=150)
    member = models.ForeignKey("Member", on_delete=models.CASCADE, related_name="payer_links")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("first_name", "last_name", "member")
        indexes = [models.Index(fields=["last_name", "first_name"])]

    def __str__(self):
        return f"{self.first_name} {self.last_name} -> {self.member}"



class DaysOfWeek(models.TextChoices):
    MONDAY = 'mon', 'Monday'
    TUESDAY = 'tue', 'Tuesday'
    WEDNESDAY = 'wed', 'Wednesday'
    THURSDAY = 'thu', 'Thursday'
    FRIDAY = 'fri', 'Friday'
    SATURDAY = 'sat', 'Saturday'
    SUNDAY = 'sun', 'Sunday'


class Class(models.Model):
    TYPE = [
        ('adult', 'Adult'),
        ('kids', 'Kids'),
        ('open', 'Open'),
    ]

    name = models.CharField(max_length=100)
    type = models.CharField(max_length=20, choices = TYPE)

    instructor = models.ForeignKey(
        "Staff",
        on_delete=models.CASCADE,
        related_name="classes"
    )

    days_of_week = MultiSelectField(
        choices=DaysOfWeek.choices,
        max_length=27
    )

    start_time = models.TimeField()
    end_time = models.TimeField()
    start_date = models.DateField()
    end_date = models.DateField(null=True, blank=True)

    is_active = models.BooleanField(default=True)

    def __str__(self):
        return self.name
    
# SESSION MODELS. SESSIONS ARE INDIVIDUAL INSTANCES OF THE CLASS TEMPLATE
# EVERY SESSION WILL HERITE THE CLASS DATE AND TIME AND HAVE A 
# ATTENDANCE LIST. 

class ClassSession(models.Model):
    class_template = models.ForeignKey(
        Class,
        on_delete=models.CASCADE,
        related_name="sessions"
    )

    date = models.DateField()

    start_time = models.TimeField(null=True, blank=True)
    end_time = models.TimeField(null=True, blank=True)

    instructor = models.ForeignKey(
        "Staff",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="sessions"
    )

    is_canceled = models.BooleanField(default=False)
    attendance_reported_at = models.DateTimeField(null=True, blank=True)

    notes = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("class_template", "date")
        ordering = ["-date"]

    def __str__(self):
        return f"{self.class_template.name} — {self.date}"
    
    def display_time(self):
        if self.is_canceled:
            return "Canceled"
        return f"{self.effective_start_time} – {self.effective_end_time}"
    
    @cached_property
    def effective_instructor(self):
        if self.is_canceled:
            return None
        return self.instructor or self.class_template.instructor

    @cached_property
    def effective_start_time(self):
        if self.is_canceled:
            return None
        return self.start_time or self.class_template.start_time

    @cached_property
    def effective_end_time(self):
        if self.is_canceled:
            return None
        return self.end_time or self.class_template.end_time

class SessionAttendance(models.Model):
    session = models.ForeignKey(ClassSession, on_delete=models.CASCADE)
    member = models.ForeignKey(Member, on_delete=models.CASCADE)
    present = models.BooleanField(default=True)
    is_automatic = models.BooleanField(default=False, help_text="Automatically generated roster entry; staff-added entries are preserved.")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["session", "member"], name="unique_session_member_attendance")]

class Technique(models.Model):
    name = models.CharField(max_length=100, null=True, blank=True)
    def __str__(self):
        return self.name

class Position(models.Model):
    name = models.CharField(max_length=100, null=True, blank=True)
    def __str__(self):
        return self.name

class Guard(models.Model):
    name = models.CharField(max_length=100, null=True, blank=True)
    def __str__(self):
        return self.name

class Submission(models.Model):
    name = models.CharField(max_length=100, null=True, blank=True)
    def __str__(self):
        return self.name

class SessionTechnique(models.Model):
    session = models.ForeignKey(ClassSession, on_delete=models.CASCADE, null=True,
    blank=True)
    technique = models.ForeignKey(Technique, on_delete=models.CASCADE, null=True,
    blank=True)


class Attendance(models.Model):
    member = models.ForeignKey(
        "Member",
        on_delete=models.CASCADE,
        related_name="attendance"
    )
    Class = models.ForeignKey(
        "Class",
        on_delete=models.CASCADE,
        related_name="attendance",
        null=True
    )

    technique = models.ForeignKey("Technique", on_delete=models.PROTECT, related_name="technique", null=True, blank=True)
    position = models.ForeignKey("Position", on_delete=models.PROTECT, related_name="position", null=True, blank=True)
    guard = models.ForeignKey("Guard", on_delete=models.PROTECT, related_name="guard", null=True, blank=True)
    submission = models.ForeignKey("Submission", on_delete=models.PROTECT, related_name="submission", null=True, blank=True)
    comment = models.TextField(null=True, blank=True)

    date = models.DateField(auto_now_add=False)
    timestamp = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.member} attended Session {self.class_schedule.id} on {self.date}"


class BeltPromotion(models.Model):
    member = models.ForeignKey(
        "Member",
        on_delete=models.CASCADE,
        related_name="belt_promotions",
    )
    old_rank = models.CharField(max_length=50, choices=BeltRank.choices)
    old_stripes = models.SmallIntegerField(
        validators=[MinValueValidator(0), MaxValueValidator(12)],
        default=0
    )
    new_rank = models.CharField(max_length=50, choices=BeltRank.choices)
    new_stripes = models.SmallIntegerField(
        validators=[MinValueValidator(0), MaxValueValidator(12)],
        default=0
    )
    promotion_date = models.DateField()
    promoted_by = models.ForeignKey(
        "Staff",
        on_delete=models.SET_NULL,
        null=True,
        related_name="promotions_given"
    )
    notes = models.TextField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    # ----------------------------
    # Belt helpers
    # ----------------------------
    
    @staticmethod
    def get_belt_order_for_member(member):
        """
        Return the appropriate belt order for a member based on their age.
        Returns KID_BELT_ORDER for members under 16, ADULT_BELT_ORDER otherwise.
        """
        if member and member.date_of_birth:
            today = timezone.localdate()
            age = today.year - member.date_of_birth.year - ((today.month, today.day) < (member.date_of_birth.month, member.date_of_birth.day))
            if age < 16:
                return KID_BELT_ORDER
        return ADULT_BELT_ORDER
    
    @staticmethod
    def belt_index(belt, member=None):
        """
        Return the index of a belt in the correct belt hierarchy.
        Works for both adult belts and kid belts based on member's age.
        """
        if member:
            belt_order = BeltPromotion.get_belt_order_for_member(member)
            if belt in belt_order:
                return belt_order.index(belt)
        
        # Fallback: check both orders
        if belt in ADULT_BELT_ORDER:
            return ADULT_BELT_ORDER.index(belt)
        if belt in KID_BELT_ORDER:
            return KID_BELT_ORDER.index(belt)
        return -1  # unknown belt

    @staticmethod
    def is_higher_belt(old, new, member=None):
        return BeltPromotion.belt_index(new, member) > BeltPromotion.belt_index(old, member)

    # ----------------------------
    # Validation
    # ----------------------------
    def clean(self):
        super().clean()

        if not self.old_rank or not self.new_rank:
            return

        # Get member - it might be set via the member_id field
        # Since this is called before save, we need to check if member is set
        member = getattr(self, 'member', None)
        
        # If member is not set yet (during validation before save), 
        # we can't do the age-based validation.
        # We'll skip the age-specific validation and use a fallback.
        # The form's clean will handle the actual validation with the member.
        if member is None:
            # During initial validation before member is assigned, skip belt order validation
            # The form will handle the actual validation
            return

        # Get appropriate belt order based on member's age
        belt_order = self.get_belt_order_for_member(member)

        # 1️⃣ Belt rank must move forward
        try:
            if belt_order.index(self.new_rank) < belt_order.index(self.old_rank):
                raise ValidationError(
                    {"new_rank": "New belt rank cannot be lower than the current rank."}
                )
        except ValueError:
            # If belt not found in the order, skip validation
            pass

        # 2️⃣ Same belt → stripes must increase
        if self.new_rank == self.old_rank:
            if self.new_stripes <= self.old_stripes:
                raise ValidationError(
                    {"new_stripes": "Stripes must increase when promoting within the same belt."}
                )

        # 3️⃣ New belt → stripes must reset
        if self.new_rank != self.old_rank and self.new_stripes != 0:
            raise ValidationError(
                {"new_stripes": "Stripes must be 0 when moving to a new belt."}
            )
        
    def save(self, *args, **kwargs):
        if not self.old_rank:
            self.old_rank = self.member.belt_rank
            self.old_stripes = self.member.stripes
        super().save(*args, **kwargs)


class Curriculum(models.Model):
    year = models.SmallIntegerField()
    week = models.PositiveSmallIntegerField (null=True, blank=True )
    theme = models.ForeignKey(
        "Technique",
        on_delete=models.SET_NULL,
        null=True,
        related_name="theme"
    )

    def __str__(self):
        return f"Curriculum of {self.year}, week {self.week} is {self.theme}"
    

# WAIVER MODELS

# User = settings.AUTH_USER_MODEL

class WaiverVersion(models.Model):

    ADULT = "adult"
    MINOR = "minor"

    WAIVER_TYPE_CHOICES = [
        (ADULT, "Adult Waiver"),
        (MINOR, "Minor Waiver"),
    ]

    waiver_type = models.CharField(
        max_length=10,
        choices=WAIVER_TYPE_CHOICES,
        #default=ADULT,          # ✅ TEMP DEFAULT
    )

    version = models.CharField(
        max_length=20,
        help_text="Legal version label, e.g. 2025-01",
        #default="legacy",       # ✅ TEMP DEFAULT
    )

    content = models.TextField(default="Temp")

    is_active = models.BooleanField(default=True)

    effective_date = models.DateField(
        #default=timezone.localdate # ✅ TEMP DEFAULT
        )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-effective_date"]
        unique_together = ("waiver_type", "version")

    def __str__(self):
        return f"{self.get_waiver_type_display()} v{self.version}"
    
    def content_hash(self):
        return hashlib.sha256(self.content.encode("utf-8")).hexdigest()

    
class WaiverSignature(models.Model):
    ADULT = "adult"
    MINOR = "minor"

    PARTICIPANT_TYPE_CHOICES = [
        (ADULT, "Adult"),
        (MINOR, "Minor"),
    ]

    participant_type = models.CharField(
        max_length=10,
        choices=PARTICIPANT_TYPE_CHOICES
    )

    waiver_version = models.ForeignKey(
        WaiverVersion,
        on_delete=models.PROTECT
    )

    # Linked member (optional but recommended)
    member = models.ForeignKey(
        Member,
        on_delete=models.CASCADE,
        related_name="waivers",
        null=True,
        blank=True
    )

    # Participant names
    participant_first_name = models.CharField(max_length=100)
    participant_last_name = models.CharField(max_length=100)
    participant_dob = models.DateField(null=True, blank=True)
    reported_belt_rank = models.CharField(max_length=50, choices=BeltRank.choices, blank=True, default="")
    reported_belt_degree = models.PositiveSmallIntegerField(null=True, blank=True, help_text="Degree of reported black belt; preserves legacy coral/red waiver distinctions.")

    # Parent / Guardian (required for minors)
    guardian_first_name = models.CharField(max_length=100, blank=True)
    guardian_last_name = models.CharField(max_length=100, blank=True)
    guardian_relationship = models.CharField(
        max_length=100,
        blank=True
    )

    # Signature data
    signature = models.TextField(
        help_text="Typed name or base64 image data"
    )

    agreed = models.BooleanField(default=False)

    # Optional biometric consent, independently recorded with the waiver.
    # Null denotes legacy waivers: never infer consent from an old signature.
    biometric_consent = models.BooleanField(null=True, blank=True, default=None)
    biometric_notice_version = models.CharField(max_length=30, blank=True, default="")

    # Audit trail
    signed_at = models.DateTimeField(auto_now_add=True)
    ip_address = models.GenericIPAddressField()
    user_agent = models.TextField(blank=True)

    # Voiding
    is_void = models.BooleanField(default=False)
    void_reason = models.TextField(blank=True)

    def __str__(self):
        if self.participant_type == WaiverSignature.MINOR:
            return f"{self.participant_first_name} {self.participant_last_name} – {self.participant_type} (Guardian: {self.guardian_first_name} {self.guardian_last_name})"
        return f"{self.participant_first_name} {self.participant_last_name} – {self.participant_type}"
    
    @property
    def participant_full_name(self):
        """Return participant's full name."""
        return f"{self.participant_first_name} {self.participant_last_name}"

    @property
    def guardian_full_name(self):
        """Return guardian's full name."""
        if self.guardian_first_name or self.guardian_last_name:
            return f"{self.guardian_first_name} {self.guardian_last_name}".strip()
        return ""


class BiometricDeletionJob(models.Model):
    """Persistent, auditable deletion request; AWS failures remain retryable."""
    member = models.ForeignKey("Member", on_delete=models.PROTECT, related_name="biometric_deletion_jobs")
    reason = models.CharField(max_length=32, choices=[("revocation", "Revocation"), ("retention", "Retention"), ("manual", "Manual")])
    status = models.CharField(max_length=16, default="pending", choices=[("pending", "Pending"), ("completed", "Completed"), ("failed", "Failed")])
    requested_at = models.DateTimeField(default=timezone.now)
    last_attempt_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    attempts = models.PositiveIntegerField(default=0)
    last_error = models.TextField(blank=True)
    deleted_face_count = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["-requested_at"]


class BiometricConsentRecord(models.Model):
    id = models.BigAutoField(primary_key=True)
    """Append-only signed decision, independent from historical liability waivers."""
    member = models.ForeignKey("Member", null=True, blank=True, on_delete=models.PROTECT, related_name="biometric_consent_records")
    decision = models.CharField(max_length=10, choices=[("grant", "Grant"), ("decline", "Decline")])
    notice_version = models.CharField(max_length=60)
    notice_text = models.TextField()
    notice = models.ForeignKey("BiometricNoticeVersion", null=True, blank=True, on_delete=models.PROTECT)
    waiver_signature = models.OneToOneField("WaiverSignature", null=True, blank=True, on_delete=models.PROTECT, related_name="biometric_decision")
    signer_name = models.CharField(max_length=200)
    guardian_relationship = models.CharField(max_length=100, blank=True)
    signature = models.TextField()
    signed_at = models.DateTimeField(auto_now_add=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.TextField(blank=True)

    class Meta:
        ordering = ["-signed_at", "-pk"]


class BiometricNoticeVersion(models.Model):
    id = models.BigAutoField(primary_key=True)
    """Versioned biometric notice; legal approval must be independently documented."""
    version = models.CharField(max_length=60, unique=True)
    title = models.CharField(max_length=200, default="Biometric Information Privacy Notice and Consent")
    content = models.TextField()
    effective_date = models.DateField(null=True, blank=True)
    is_approved = models.BooleanField(default=False)
    is_active = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey("crm.User", null=True, blank=True, on_delete=models.SET_NULL)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.version


class BiometricConsentVerification(models.Model):
    id = models.BigAutoField(primary_key=True)
    """Separate staff attestation; signed consent record remains unchanged."""
    consent = models.OneToOneField("BiometricConsentRecord", on_delete=models.PROTECT, related_name="verification")
    verified_by = models.ForeignKey("crm.User", on_delete=models.PROTECT)
    verified_at = models.DateTimeField(auto_now_add=True)
    method = models.CharField(max_length=120)
    notes = models.TextField(blank=True)


class BiometricConsentWithdrawal(models.Model):
    id = models.BigAutoField(primary_key=True)
    """Append-only withdrawal. Do not rewrite the original signed consent."""
    member = models.ForeignKey("Member", on_delete=models.PROTECT, related_name="biometric_withdrawals")
    requested_by = models.ForeignKey("crm.User", on_delete=models.PROTECT)
    requested_at = models.DateTimeField(auto_now_add=True)
    reason = models.CharField(max_length=200, default="Member or guardian request")
