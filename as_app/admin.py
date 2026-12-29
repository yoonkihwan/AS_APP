"""AS 관리 사이트의 기존 등록 순서와 관리자 클래스 가져오기 경로를 유지한다."""

from django.contrib import admin

from as_project.admin_mixins import CustomTitleMixin as CustomTitleMixin
from as_project.admin_mixins import NoRelatedButtonsMixin as NoRelatedButtonsMixin

from .admin_views.common import CompositeDisplayMixin as CompositeDisplayMixin
from .admin_views.common import StatusBadgeMixin as StatusBadgeMixin
from .admin_views.history import ASHistoryAdmin
from .admin_views.history import TicketUsedPartInline as TicketUsedPartInline
from .admin_views.inbound import ASTicketInline as ASTicketInline
from .admin_views.inbound import InboundBatchAdmin, InboundTicketAdmin
from .admin_views.legacy import OutboundTicketAdmin, OutsourcedTicketAdmin
from .admin_views.master import (
    BrandAdmin,
    CompanyAdmin,
    CompanyCategoryAdmin,
    OutsourceCompanyAdmin,
    ToolAdmin,
)
from .admin_views.parts import PartAdmin, RepairPresetAdmin
from .admin_views.repairs import (
    EstimateRegistrationAdmin,
    HoldTicketAdmin,
    RepairTicketAdmin,
)
from .admin_views.repairs import RepairTicketForm as RepairTicketForm
from .admin_views.settlement import EstimateTicketAdmin, TaxInvoiceTicketAdmin
from .admin_views.status import StatusRegistrationAdmin
from .admin_views.suggestions import ImprovementRequestAdmin
from .filters import MultiSelectFilterMixin as MultiSelectFilterMixin
from .forms import ASTicketForm as ASTicketForm
from .forms import PartForm as PartForm
from .models import (
    ASHistory,
    Brand,
    Company,
    CompanyCategory,
    EstimateRegistration,
    EstimateTicket,
    HoldTicket,
    ImprovementRequest,
    InboundBatch,
    InboundTicket,
    OutboundTicket,
    OutsourceCompany,
    OutsourcedTicket,
    Part,
    RepairPreset,
    RepairTicket,
    StatusRegistration,
    TaxInvoiceTicket,
    Tool,
)
from .models import (
    ASTicket as ASTicket,
)
from .models import (
    TicketUsedPart as TicketUsedPart,
)

# 사이트 등록은 이 진입점에서만 수행한다.
admin.site.register(CompanyCategory, CompanyCategoryAdmin)
admin.site.register(Company, CompanyAdmin)
admin.site.register(Brand, BrandAdmin)
admin.site.register(Tool, ToolAdmin)
admin.site.register(Part, PartAdmin)
admin.site.register(RepairPreset, RepairPresetAdmin)
admin.site.register(OutsourceCompany, OutsourceCompanyAdmin)
admin.site.register(InboundBatch, InboundBatchAdmin)
admin.site.register(InboundTicket, InboundTicketAdmin)
admin.site.register(RepairTicket, RepairTicketAdmin)
admin.site.register(HoldTicket, HoldTicketAdmin)
admin.site.register(OutsourcedTicket, OutsourcedTicketAdmin)
admin.site.register(OutboundTicket, OutboundTicketAdmin)
admin.site.register(ASHistory, ASHistoryAdmin)
admin.site.register(EstimateTicket, EstimateTicketAdmin)
admin.site.register(TaxInvoiceTicket, TaxInvoiceTicketAdmin)
admin.site.register(ImprovementRequest, ImprovementRequestAdmin)
admin.site.register(EstimateRegistration, EstimateRegistrationAdmin)
admin.site.register(StatusRegistration, StatusRegistrationAdmin)
