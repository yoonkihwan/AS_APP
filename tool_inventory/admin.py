"""툴 관리자 사이트에서 업무별 화면과 자동완성 대상을 기존 순서로 등록한다."""

from master_data.models import Brand, Company, OutsourceCompany, Tool

from .admin_views.batches import InventoryBatchAdmin, OutboundBatchAdmin
from .admin_views.history import (
    InventoryAdmin, LegacyInventoryAdmin, OutboundInventoryAdmin, ToolStockSummaryAdmin,
)
from .admin_views.site import (
    ToolBrandAdmin, ToolCompanyAdmin, ToolInventoryAdminSite, ToolOutsourceCompanyAdmin, ToolToolAdmin,
)
from .models import (
    Inventory, InventoryBatch, LegacyInventory, OutboundBatch, OutboundInventory, TodoItem, ToolStockSummary,
)
from .todo import TodoItemAdmin

tool_admin_site = ToolInventoryAdminSite(name="tool_admin")
tool_admin_site.register(TodoItem, TodoItemAdmin)

# 툴 사이트의 자동완성은 같은 사이트에 등록한 기준정보 관리자를 참조한다.
tool_admin_site.register(OutsourceCompany, ToolOutsourceCompanyAdmin)
tool_admin_site.register(Company, ToolCompanyAdmin)
tool_admin_site.register(Brand, ToolBrandAdmin)
tool_admin_site.register(Tool, ToolToolAdmin)

tool_admin_site.register(Inventory, InventoryAdmin)
tool_admin_site.register(InventoryBatch, InventoryBatchAdmin)
tool_admin_site.register(OutboundBatch, OutboundBatchAdmin)
tool_admin_site.register(OutboundInventory, OutboundInventoryAdmin)
tool_admin_site.register(LegacyInventory, LegacyInventoryAdmin)
tool_admin_site.register(ToolStockSummary, ToolStockSummaryAdmin)
