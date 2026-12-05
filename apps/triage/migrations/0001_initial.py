import apps.core.ids
import django.db.models.deletion
import django.db.models.functions.datetime
import pgtrigger.compiler
import pgtrigger.migrations
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        ('ai', '0001_initial'),
        ('care', '0001_initial'),
        ('comms', '0001_initial'),
        ('facilities', '0001_initial'),
        ('mothers', '0001_initial'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='Concern',
            fields=[
                ('id', models.UUIDField(default=apps.core.ids.uuid7, editable=False, primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now(), editable=False)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('short_code', models.CharField(max_length=12, unique=True)),
                ('kind', models.CharField(choices=[('concern', 'Concern'), ('callback', 'Callback'), ('info_request', 'Info Request')], default='concern', max_length=14)),
                ('channel', models.CharField(max_length=10)),
                ('submitted_via', models.CharField(choices=[('mother', 'Mother'), ('chw', 'Chw')], default='mother', max_length=6)),
                ('client_uuid', models.UUIDField(blank=True, null=True)),
                ('status', models.CharField(choices=[('open', 'Open'), ('in_review', 'In Review'), ('awaiting_info', 'Awaiting Info'), ('actioned', 'Actioned'), ('closed', 'Closed')], default='open', max_length=14)),
                ('submitted_at', models.DateTimeField()),
                ('first_response_at', models.DateTimeField(blank=True, null=True)),
                ('safety_message_sent_at', models.DateTimeField(blank=True, null=True)),
                ('metadata', models.JSONField(blank=True, default=dict)),
                ('assigned_facility', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='concerns', to='facilities.facility')),
                ('assigned_to', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('conversation', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='concerns', to='comms.conversation')),
                ('episode', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='concerns', to='care.pregnancyepisode')),
                ('mother', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='concerns', to='mothers.mother')),
                ('source_message', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='concerns', to='comms.message')),
                ('submitted_by_chw', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
            ],
        ),
        migrations.CreateModel(
            name='ConcernCategory',
            fields=[
                ('id', models.UUIDField(default=apps.core.ids.uuid7, editable=False, primary_key=True, serialize=False)),
                ('taxonomy_version', models.CharField(max_length=30)),
                ('code', models.SlugField(max_length=60)),
                ('label_en', models.CharField(max_length=200)),
                ('label_sw', models.CharField(blank=True, max_length=200)),
                ('is_clinically_approved', models.BooleanField(default=False)),
                ('approved_at', models.DateTimeField(blank=True, null=True)),
                ('is_active', models.BooleanField(default=True)),
                ('approved_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
            ],
        ),
        migrations.CreateModel(
            name='ConcernEscalation',
            fields=[
                ('id', models.UUIDField(default=apps.core.ids.uuid7, editable=False, primary_key=True, serialize=False)),
                ('recorded_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now(), editable=False)),
                ('trigger', models.CharField(choices=[('rule_urgent', 'Rule Urgent'), ('unreviewed_timeout', 'Unreviewed Timeout'), ('comms_failure', 'Comms Failure'), ('provider', 'Provider')], max_length=20)),
                ('level', models.PositiveSmallIntegerField(default=1)),
                ('notified_role', models.CharField(blank=True, max_length=24)),
                ('occurred_at', models.DateTimeField()),
                ('concern', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='escalations', to='triage.concern')),
                ('notified_user', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'abstract': False,
            },
        ),
        migrations.CreateModel(
            name='ConcernSuggestion',
            fields=[
                ('id', models.UUIDField(default=apps.core.ids.uuid7, editable=False, primary_key=True, serialize=False)),
                ('recorded_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now(), editable=False)),
                ('source', models.CharField(choices=[('rules', 'Rules'), ('model', 'Model')], max_length=5)),
                ('suggested_priority', models.CharField(blank=True, choices=[('routine', 'Routine'), ('prompt', 'Prompt')], max_length=8)),
                ('uncertain', models.BooleanField(default=False)),
                ('requires_human_review', models.BooleanField(default=True)),
                ('is_shadow', models.BooleanField(default=False)),
                ('confidence', models.FloatField(blank=True, null=True)),
                ('payload', models.JSONField(blank=True, default=dict)),
                ('latency_ms', models.PositiveIntegerField(blank=True, null=True)),
                ('occurred_at', models.DateTimeField()),
                ('category', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='suggestions', to='triage.concerncategory')),
                ('concern', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='suggestions', to='triage.concern')),
                ('model_version', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='suggestions', to='ai.modelversion')),
            ],
            options={
                'abstract': False,
            },
        ),
        migrations.CreateModel(
            name='ConcernDecision',
            fields=[
                ('id', models.UUIDField(default=apps.core.ids.uuid7, editable=False, primary_key=True, serialize=False)),
                ('recorded_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now(), editable=False)),
                ('action', models.CharField(choices=[('classify', 'Classify'), ('confirm', 'Confirm'), ('override', 'Override'), ('request_info', 'Request Info'), ('call', 'Call'), ('escalate', 'Escalate'), ('acknowledge', 'Acknowledge'), ('refer', 'Refer'), ('close', 'Close')], max_length=14)),
                ('rationale', models.TextField(blank=True)),
                ('occurred_at', models.DateTimeField()),
                ('call_session', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='decisions', to='comms.callsession')),
                ('concern', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='decisions', to='triage.concern')),
                ('consultation', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='decisions', to='comms.consultation')),
                ('final_category', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='decisions', to='triage.concerncategory')),
                ('provider', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('suggestion', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='decisions', to='triage.concernsuggestion')),
            ],
            options={
                'abstract': False,
            },
        ),
        migrations.CreateModel(
            name='RuleSet',
            fields=[
                ('id', models.UUIDField(default=apps.core.ids.uuid7, editable=False, primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now(), editable=False)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('name', models.CharField(max_length=100)),
                ('version', models.PositiveIntegerField()),
                ('status', models.CharField(choices=[('draft', 'Draft'), ('approved', 'Approved'), ('retired', 'Retired')], default='draft', max_length=8)),
                ('definition', models.JSONField(default=dict)),
                ('approved_at', models.DateTimeField(blank=True, null=True)),
                ('approved_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
            ],
        ),
        migrations.AddField(
            model_name='concernsuggestion',
            name='ruleset',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='suggestions', to='triage.ruleset'),
        ),
        migrations.AddIndex(
            model_name='concern',
            index=models.Index(condition=models.Q(('status__in', ['open', 'in_review', 'awaiting_info'])), fields=['assigned_facility', 'status', 'submitted_at'], name='concern_review_queue_idx'),
        ),
        migrations.AddIndex(
            model_name='concern',
            index=models.Index(fields=['mother', '-submitted_at'], name='concern_mother_time_idx'),
        ),
        migrations.AddConstraint(
            model_name='concern',
            constraint=models.UniqueConstraint(condition=models.Q(('client_uuid__isnull', False)), fields=('client_uuid',), name='concern_unique_client_uuid'),
        ),
        migrations.AddConstraint(
            model_name='concern',
            constraint=models.CheckConstraint(condition=models.Q(('first_response_at__isnull', True), ('first_response_at__gte', models.F('submitted_at')), _connector='OR'), name='concern_response_after_submission'),
        ),
        migrations.AddConstraint(
            model_name='concerncategory',
            constraint=models.UniqueConstraint(fields=('taxonomy_version', 'code'), name='concerncategory_unique'),
        ),
        migrations.AddConstraint(
            model_name='concerncategory',
            constraint=models.CheckConstraint(condition=models.Q(('is_clinically_approved', False), models.Q(('approved_at__isnull', False), ('approved_by__isnull', False)), _connector='OR'), name='concerncategory_approval_complete'),
        ),
        migrations.AddIndex(
            model_name='concernescalation',
            index=models.Index(fields=['concern', 'occurred_at'], name='escalation_concern_time_idx'),
        ),
        pgtrigger.migrations.AddTrigger(
            model_name='concernescalation',
            trigger=pgtrigger.compiler.Trigger(name='append_only', sql=pgtrigger.compiler.UpsertTriggerSql(func="RAISE EXCEPTION 'pgtrigger: Cannot update or delete rows from % table', TG_TABLE_NAME;", hash='f9e5bb129f283b41b45a4af31b768dc3e7071746', operation='UPDATE OR DELETE', pgid='pgtrigger_append_only_3eb82', table='triage_concernescalation', when='BEFORE')),
        ),
        migrations.AddIndex(
            model_name='concerndecision',
            index=models.Index(fields=['concern', 'occurred_at'], name='decision_concern_time_idx'),
        ),
        migrations.AddConstraint(
            model_name='concerndecision',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('action', 'override'), _negated=True), models.Q(('rationale', ''), _negated=True), _connector='OR'), name='concerndecision_override_needs_rationale'),
        ),
        migrations.AddConstraint(
            model_name='concerndecision',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('action__in', ['confirm', 'override']), _negated=True), ('suggestion__isnull', False), _connector='OR'), name='concerndecision_confirm_override_needs_suggestion'),
        ),
        pgtrigger.migrations.AddTrigger(
            model_name='concerndecision',
            trigger=pgtrigger.compiler.Trigger(name='append_only', sql=pgtrigger.compiler.UpsertTriggerSql(func="RAISE EXCEPTION 'pgtrigger: Cannot update or delete rows from % table', TG_TABLE_NAME;", hash='ef4753974dc557a4ceda31481e5a2d0a8c72a2f4', operation='UPDATE OR DELETE', pgid='pgtrigger_append_only_c6392', table='triage_concerndecision', when='BEFORE')),
        ),
        migrations.AddConstraint(
            model_name='ruleset',
            constraint=models.UniqueConstraint(fields=('name', 'version'), name='ruleset_unique'),
        ),
        migrations.AddConstraint(
            model_name='ruleset',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('status', 'approved'), _negated=True), models.Q(('approved_at__isnull', False), ('approved_by__isnull', False)), _connector='OR'), name='ruleset_approved_needs_signoff'),
        ),
        migrations.AddIndex(
            model_name='concernsuggestion',
            index=models.Index(fields=['concern', 'occurred_at'], name='suggestion_concern_time_idx'),
        ),
        migrations.AddConstraint(
            model_name='concernsuggestion',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('model_version__isnull', True), ('ruleset__isnull', False), ('source', 'rules')), models.Q(('model_version__isnull', False), ('ruleset__isnull', True), ('source', 'model')), _connector='OR'), name='concernsuggestion_source_matches_producer'),
        ),
        migrations.AddConstraint(
            model_name='concernsuggestion',
            constraint=models.CheckConstraint(condition=models.Q(('requires_human_review', True)), name='concernsuggestion_always_human_reviewed'),
        ),
        pgtrigger.migrations.AddTrigger(
            model_name='concernsuggestion',
            trigger=pgtrigger.compiler.Trigger(name='append_only', sql=pgtrigger.compiler.UpsertTriggerSql(func="RAISE EXCEPTION 'pgtrigger: Cannot update or delete rows from % table', TG_TABLE_NAME;", hash='86cc502d026342eb6174a1419a5084d437cbc0d6', operation='UPDATE OR DELETE', pgid='pgtrigger_append_only_f0a1f', table='triage_concernsuggestion', when='BEFORE')),
        ),
    ]
