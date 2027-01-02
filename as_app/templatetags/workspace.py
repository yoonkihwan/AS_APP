"""공통 헤더와 직원 포털에만 업무 메뉴 설정을 조회한다."""

from django import template

from as_project.workspace import work_context

register = template.Library()


@register.simple_tag
def work_menu(request) -> dict:
    """본문 일부를 다시 읽는 요청에는 업무 메뉴와 즐겨찾기를 조회하지 않는다."""
    return work_context(request)
