import re
from django.contrib.auth import authenticate
from django.utils import timezone
from rest_framework_simplejwt.exceptions import AuthenticationFailed
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer
from rest_framework import serializers
from .models import User, Brand, Category, BrandSubscription, KeywordAlert, Offer, OfferReport, OfferSource


class RegisterSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True)

    class Meta:
        model = User
        fields = ['id', 'first_name', 'last_name', 'username', 'email', 'phone', 'password']
        extra_kwargs = {
            'first_name': {'required': True, 'allow_blank': False},
            'last_name': {'required': True, 'allow_blank': False},
        }

    def validate_email(self, value):
        value = value.lower()
        if User.objects.filter(email__iexact=value).exists():
            raise serializers.ValidationError('Există deja un cont cu acest email.')
        return value

    def validate_password(self, value):
        errors = []
        if not 8 <= len(value) <= 64:
            errors.append('Parola trebuie să aibă între 8 și 64 de caractere.')
        if not re.search(r'[A-Z]', value):
            errors.append('Parola trebuie să conțină o literă mare.')
        if not re.search(r'\d', value):
            errors.append('Parola trebuie să conțină o cifră.')
        if not re.search(r'[^A-Za-z0-9]', value):
            errors.append('Parola trebuie să conțină un caracter special.')
        if errors:
            raise serializers.ValidationError(errors)
        return value

    def create(self, validated_data):
        # create_user hashuiește parola automat (PBKDF2)
        return User.objects.create_user(**validated_data)


class UserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = [
            'id',
            'first_name',
            'last_name',
            'username',
            'email',
            'phone',
            'date_joined',
            'notifications_paused_until',
            'min_discount_percentage',
        ]


class NotificationSnoozeSerializer(serializers.Serializer):
    duration_minutes = serializers.IntegerField(
        required=False,
        allow_null=True,
        min_value=1,
        max_value=43200,
    )
    paused_until = serializers.DateTimeField(
        required=False,
        allow_null=True,
    )

    def validate(self, attrs):
        if 'duration_minutes' not in attrs and 'paused_until' not in attrs:
            raise serializers.ValidationError(
                'Specifică durata sau data până la care vrei să pui notificările pe pauză.'
            )
        if attrs.get('paused_until') is not None and attrs['paused_until'] <= timezone.now():
            raise serializers.ValidationError(
                {'paused_until': 'Data trebuie să fie în viitor.'}
            )
        return attrs


class LoginSerializer(serializers.Serializer):
    identifier = serializers.CharField(write_only=True)
    password = serializers.CharField(write_only=True)

    def validate(self, attrs):
        identifier = attrs['identifier'].strip()
        user = User.objects.filter(email__iexact=identifier).first()
        if user is None:
            user = User.objects.filter(username__iexact=identifier).first()

        authenticated_user = authenticate(
            request=self.context.get('request'),
            email=user.email if user else identifier,
            password=attrs['password'],
        )
        if authenticated_user is None:
            raise AuthenticationFailed('Nu există un cont cu aceste date de autentificare.')

        refresh = TokenObtainPairSerializer.get_token(authenticated_user)
        return {
            'refresh': str(refresh),
            'access': str(refresh.access_token),
        }


class CategoryOptionSerializer(serializers.ModelSerializer):
    class Meta:
        model = Category
        fields = ['id', 'name']


class BrandSerializer(serializers.Serializer):
    id = serializers.IntegerField(read_only=True)
    name = serializers.CharField(read_only=True)
    official_website = serializers.URLField(read_only=True)
    categories = serializers.SerializerMethodField()

    def get_categories(self, brand):
        categories = brand.categories.filter(fl_disabled=False)
        return CategoryOptionSerializer(categories, many=True).data 


class BrandSubscriptionSerializer(serializers.ModelSerializer):
    brand = BrandSerializer(read_only=True)
    categories = CategoryOptionSerializer(many=True, read_only=True)

    class Meta:
        model = BrandSubscription
        fields = ['id', 'brand', 'categories', 'is_favorite', 'min_discount_percentage', 'created_at']


class BrandSubscriptionFavoriteSerializer(serializers.Serializer):
    is_favorite = serializers.BooleanField()


class MinDiscountSerializer(serializers.Serializer):
    # null removes the threshold (for a brand: falls back to the user's default).
    min_discount_percentage = serializers.IntegerField(min_value=0, max_value=100, allow_null=True)


class BrandSubscriptionWriteSerializer(serializers.Serializer):
    brand_id = serializers.PrimaryKeyRelatedField(
        source='brand', 
        queryset=Brand.objects.filter(fl_disabled=False)
    )
    category_ids = serializers.PrimaryKeyRelatedField(
        source='categories', 
        queryset=Category.objects.filter(fl_disabled=False), 
        many=True, 
        required=False
    )

    def validate(self, attrs):
        brand = attrs['brand']
        categories = attrs.get('categories', [])
        if any(category.brand_id != brand.id for category in categories):
            raise serializers.ValidationError(
                {'category_ids': 'Toate categoriile trebuie să aparțină brandului selectat.'}
            )
        return attrs

    def create(self, validated_data):
        categories = validated_data.get('categories', [])
        subscription, _ = BrandSubscription.objects.get_or_create(
            user=self.context['request'].user, 
            brand=validated_data['brand']
        )
        subscription.categories.set(categories)
        return subscription


class KeywordAlertSerializer(serializers.ModelSerializer):
    brand_name = serializers.CharField(source='brand.name', read_only=True, default=None)
    brand_id = serializers.PrimaryKeyRelatedField(
        source='brand',
        queryset=Brand.objects.filter(fl_disabled=False),
        required=False,
        allow_null=True,
    )
    matching_offers_count = serializers.SerializerMethodField()

    class Meta:
        model = KeywordAlert
        fields = [
            'id',
            'keyword',
            'brand_id',
            'brand_name',
            'matching_offers_count',
            'created_at',
        ]

    def get_matching_offers_count(self, alert):
        counts = self.context.get('keyword_counts', {})
        return counts.get(alert.id, 0)

    def validate_keyword(self, value):
        cleaned = re.sub(r'\s+', ' ', value or '').strip()
        if len(cleaned) < 2:
            raise serializers.ValidationError(
                'Cuvântul cheie trebuie să aibă cel puțin 2 caractere.'
            )
        return cleaned

    def validate(self, attrs):
        user = self.context['request'].user
        keyword = attrs['keyword']
        brand = attrs.get('brand')
        existing = KeywordAlert.objects.filter(
            user=user,
            brand=brand,
            keyword__iexact=keyword,
        )
        if existing.exists():
            raise serializers.ValidationError(
                {'keyword': 'Ai deja o alertă activă pentru acest cuvânt cheie.'}
            )
        return attrs

    def create(self, validated_data):
        return KeywordAlert.objects.create(
            user=self.context['request'].user,
            keyword=validated_data['keyword'],
            brand=validated_data.get('brand'),
        )


class OfferReportSerializer(serializers.ModelSerializer):
    offer_id = serializers.IntegerField(read_only=True)
    offer_title = serializers.CharField(source='offer.title', read_only=True)
    brand_name = serializers.CharField(source='offer.brand.name', read_only=True)

    class Meta:
        model = OfferReport
        fields = [
            'id',
            'offer_id',
            'offer_title',
            'brand_name',
            'reason',
            'comment',
            'created_at',
        ]


class OfferSerializer(serializers.ModelSerializer):
    brand = serializers.CharField(source='brand.name', read_only=True)
    brand_id = serializers.IntegerField(read_only=True)
    categories = CategoryOptionSerializer(many=True, read_only=True)
    source_urls = serializers.SerializerMethodField()
    is_favorite = serializers.SerializerMethodField()

    class Meta:
        model = Offer
        fields = [
            'id',
            'brand',
            'brand_id',
            'title',
            'description',
            'products',
            'terms',
            'discount_percentage',
            'previous_price',
            'price',
            'valid_from',
            'valid_until',
            'created_at',
            'categories',
            'source_urls',
            'is_favorite',
        ]

    def get_is_favorite(self, offer):
        # Views that know the current user pass the ids they saved in the context.
        return offer.id in self.context.get('favorite_offer_ids', ())

    def get_source_urls(self, offer):
        return [
            source.url
            for source in offer.sources.all()
            if source.source_type == OfferSource.SourceType.WEBSITE
        ]