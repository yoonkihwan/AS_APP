"""직원 포털과 관리 화면에서 한 요청에 같은 업무 메뉴를 공유한다."""

from django import template

from as_project.workspace import work_context

register = template.Library()


@register.simple_tag(takes_context=True)
def work_menu(context, request) -> dict:
    """사이드바와 제목의 즐겨찾기는 요청마다 한 번만 조회한다."""
    if not hasattr(request, "_work_menu"):
        request._work_menu = work_context(request, context.get("section", ""))
    return request._work_menu
