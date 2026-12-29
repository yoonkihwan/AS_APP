"""최고관리자 전용 계정 승인과 활동 기록 조회를 제공한다."""

from unfold.sites import UnfoldAdminSite
from django.shortcuts import redirect
from django.contrib.auth.models import User
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.contrib.admin.models import LogEntry, ADDITION, CHANGE, DELETION
from unfold.admin import ModelAdmin, TabularInline
from unfold.forms import AdminPasswordChangeForm, UserChangeForm as UnfoldUserChangeForm, UserCreationForm
from django.contrib import admin, messages
from django.db import transaction
from unfold.decorators import display
from django.utils.html import format_html


class ActivityDisplayMixin:
    """계정 상세와 전체 활동 기록에서 같은 작업 유형과 대상 표기를 사용한다."""

    detail_length = 80
    action_styles = {
        ADDITION: ("➕ 추가", "#10b981"),
        CHANGE: ("✏️ 수정", "#3b82f6"),
        DELETION: ("🗑️ 삭제", "#ef4444"),
    }

    def display_action(self, obj):
        """작업 유형을 색상과 함께 표시한다."""
        text, color = self.action_styles.get(obj.action_flag, ("❓ 기타", "#94a3b8"))
        return format_html('<span style="color:{};font-weight:600;">{}</span>', color, text)

    @display(description="대상")
    def display_target(self, obj):
        """원본이 삭제된 경우에도 당시 기록된 이름으로 대상을 식별한다."""
        model_name = obj.content_type.name if obj.content_type else "알 수 없음"
        return format_html(
            '<span style="color:#94a3b8;">[{}]</span> <strong>{}</strong>',
            model_name, obj.object_repr or "-",
        )

    @display(description="변경 내용")
    def display_detail(self, obj):
        """화면 폭에 맞춰 변경 사항의 앞부분만 표시한다."""
        message = obj.get_change_message() or "-"
        return message[:self.detail_length] + "…" if len(message) > self.detail_length else message


class LogEntryInline(ActivityDisplayMixin, TabularInline):
    """계정 상세에서 해당 사용자의 활동 이력을 읽기 전용으로 보여 준다."""

    model = LogEntry
    fk_name = "user"
    extra = 0
    max_num = 0
    can_delete = False
    fields = readonly_fields = ("action_time", "display_action", "display_target", "display_detail")
    verbose_name = "활동 기록"
    verbose_name_plural = "최근 활동 기록 (최근 20건)"
    ordering = ["-action_time"]

    def has_add_permission(self, request, obj=None):
        """관리자가 로그를 임의로 추가하지 못하게 한다."""
        return False

    def get_queryset(self, request):
        """대상 모델의 정보를 기록과 함께 조회한다."""
        return super().get_queryset(request).select_related("content_type")

    @display(description="작업")
    def display_action(self, obj):
        """좁은 인라인에서는 짧은 열 이름을 사용한다."""
        return super().display_action(obj)


class UserAdmin(BaseUserAdmin, ModelAdmin):
    """계정을 직접 만들거나 직원이 신청한 계정의 업무 권한을 승인한다."""

    form = UnfoldUserChangeForm
    add_form = UserCreationForm
    change_password_form = AdminPasswordChangeForm

    list_display = (
        "username",
        "display_name",
        "display_role",
        "is_active",
        "display_last_login",
    )
    list_filter = ("is_superuser", "is_active")
    search_fields = ("username", "first_name", "last_name", "email")
    # 승인·승격은 선택한 사용자만 처리해야 하므로 Django의 POST 일괄 작업을 쓴다.
    actions = ["approve_as_worker", "promote_to_admin"]
    inlines = [LogEntryInline]

    def get_inlines(self, request, obj):
        """아직 활동 기록이 없는 계정 생성 화면에는 기록용 폼을 요구하지 않는다."""
        return self.inlines if obj is not None else ()

    # ── 역할 표시 컬럼 ──
    @display(description="역할")
    def display_role(self, obj):
        """관리자 여부와 승인 상태를 목록에서 구분한다."""
        if obj.is_superuser:
            color, label = "#f59e0b", "🛡️ 관리자"
        elif obj.is_staff and obj.is_active:
            color, label = "#3b82f6", "🔧 작업자"
        elif not obj.is_active:
            color, label = "#94a3b8", "⏳ 미승인"
        else:
            return format_html('<span style="color:#94a3b8;">{}</span>', "—")
        return format_html('<span style="color:{};font-weight:600;">{}</span>', color, label)

    @display(description="이름")
    def display_name(self, obj):
        """이름이 비어 있으면 자리 표시를 사용한다."""
        name = obj.get_full_name()
        return name if name.strip() else "-"

    @display(description="최근 로그인")
    def display_last_login(self, obj):
        """아직 로그인하지 않은 계정과 최근 로그인 시각을 구분한다."""
        if obj.last_login:
            return obj.last_login.strftime("%Y-%m-%d %H:%M")
        return format_html('<span style="color:#94a3b8;">{}</span>', "-")

    # ── fieldsets 단순화: groups/user_permissions 숨김 ──
    def get_fieldsets(self, request, obj=None):
        """계정 생성 후 상세 화면에서 정보와 역할을 관리한다."""
        if not obj:
            # 신규 사용자 생성 폼
            return (
                (None, {"fields": ("username", "password1", "password2")}),
            )

        return (
            (None, {"fields": ("username", "password")}),
            ("개인정보", {"fields": ("first_name", "last_name", "email")}),
            (
                "권한 설정",
                {
                    "fields": ("is_active", "is_staff", "is_superuser"),
                    "description": "관리자: is_superuser ✅ / 작업자: is_staff ✅ + is_active ✅",
                },
            ),
            ("중요 일자", {"fields": ("last_login", "date_joined")}),
        )

    def get_readonly_fields(self, request, obj=None):
        """가입·로그인 시각은 시스템에서만 기록한다."""
        if obj:
            return ("last_login", "date_joined")
        return ()

    @transaction.atomic
    def _approve(self, request, queryset, *, promote=False):
        """권한 변경과 담당자 기록을 함께 반영하며 작업자 승인 시 관리자 권한을 유지한다."""
        changes = {"is_active": True, "is_staff": True}
        if promote:
            changes["is_superuser"] = True
        count = 0
        for user in queryset:
            for field, value in changes.items():
                setattr(user, field, value)
            user.save(update_fields=list(changes))
            self.log_change(request, user, "관리자 승격" if promote else "작업자 승인")
            count += 1
        result = "관리자로 승격" if promote else "작업자로 승인"
        messages.success(request, f"{count}명의 사용자를 {result}했습니다.")

    @admin.action(permissions=["change"], description="선택 사용자: 작업자로 승인")
    def approve_as_worker(self, request, queryset):
        """선택된 계정에 직원 권한을 부여한다."""
        self._approve(request, queryset)

    @admin.action(permissions=["change"], description="선택 사용자: 관리자로 승격")
    def promote_to_admin(self, request, queryset):
        """선택된 계정에 시스템 관리자 권한까지 부여한다."""
        self._approve(request, queryset, promote=True)


class LogEntryAdmin(ActivityDisplayMixin, ModelAdmin):
    """최고관리자가 사용자별·업무별 변경 이력을 조회한다."""

    detail_length = 100
    list_select_related = ("user", "content_type")
    list_display = (
        "action_time",
        "display_user",
        "display_action",
        "display_target",
        "display_detail",
    )
    list_filter = ("action_flag", "content_type", "user")
    search_fields = ("object_repr", "change_message", "user__username")
    list_per_page = 30
    date_hierarchy = "action_time"

    class Media:
        """전체 기록의 목록 스타일을 연결한다."""

        css = {"all": ("as_app/css/row_colors.css",)}

    def has_add_permission(self, request):
        """활동 기록은 시스템에서만 작성한다."""
        return False

    def has_change_permission(self, request, obj=None):
        """기존 기록 수정을 막는다."""
        return False

    def has_delete_permission(self, request, obj=None):
        """감사 이력 삭제를 막는다."""
        return False

    @display(description="사용자")
    def display_user(self, obj):
        """사용자 이름이 없으면 계정명을 표시한다."""
        user = obj.user
        name = user.get_full_name() or user.username
        return format_html("<strong>{}</strong>", name)

    @display(description="작업 유형")
    def display_action(self, obj):
        """전체 목록의 열 제목을 유지한다."""
        return super().display_action(obj)


class SysadminSite(UnfoldAdminSite):
    """업무 화면과 계정 승인·로그 메뉴의 접근 권한을 분리한다."""

    site_title = "시스템 사용자 관리"
    site_header = "계정 가입 및 권한 승인"
    site_url = None
    index_title = "계정/권한 설정"

    def has_permission(self, request):
        """관리자(superuser)만 시스템 관리 사이트에 접근 가능"""
        return request.user.is_active and request.user.is_superuser

    def index(self, request, extra_context=None):
        """시스템 관리 진입 시 바로 계정 목록을 보여 준다."""
        return redirect("sysadmin:auth_user_changelist")


sysadmin_site = SysadminSite(name="sysadmin")
sysadmin_site.register(User, UserAdmin)
sysadmin_site.register(LogEntry, LogEntryAdmin)
