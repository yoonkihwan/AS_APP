"""발행 메뉴의 검색어와 날짜 범위 처리 기준을 통일한다."""

from django import forms


class DocumentFilters(forms.Form):
    """단계별 조회 대상 날짜는 해당 업무의 목록에서 정한다."""

    q = forms.CharField(max_length=200, required=False, label="검색어")
    start = forms.DateField(required=False, label="시작일")
    end = forms.DateField(required=False, label="종료일")

    def clean(self):
        """기간을 뒤집어 입력했을 때 전체 자료로 조회하지 않는다."""
        data = super().clean()
        if data.get("start") and data.get("end") and data["start"] > data["end"]:
            raise forms.ValidationError("시작일은 종료일보다 늦을 수 없습니다.")
        return data


def period(rows, field: str, filters: dict):
    """입력된 날짜 양끝을 포함해 해당 업무 기준일을 조회한다."""
    for key, op in (("start", "gte"), ("end", "lte")):
        if filters[key]:
            rows = rows.filter(**{f"{field}__{op}": filters[key]})
    return rows
