"""입고일자 표시명의 띄어쓰기만 현재 모델과 맞춘다. 저장된 날짜는 건드리지 않는다."""

from django.db import migrations, models


class Migration(migrations.Migration):
    """실제 테이블을 다시 만들지 않고 Django의 필드 정의만 갱신한다."""

    dependencies = [("tool_inventory", "0017_add_is_legacy_flag")]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[],
            state_operations=[
                migrations.AlterField(
                    model_name="inventory",
                    name="date",
                    field=models.DateField(verbose_name="입고일자"),
                )
            ],
        )
    ]
