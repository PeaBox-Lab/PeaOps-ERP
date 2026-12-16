"""Add HR, payroll and project timesheet tables plus company GST fields.

Revision ID: 20261130_0008
Revises: 20261119_0007
"""
import sqlalchemy as sa

from alembic import op

revision = '20261130_0008'
down_revision = '20261119_0007'
branch_labels = None
depends_on = None

NEW_TABLES = (
    'project_time_entries', 'hr_expense_claims', 'hr_payslips', 'hr_payroll_runs',
    'hr_salary_structures', 'hr_leave_requests', 'hr_leave_balances', 'hr_attendance',
    'hr_employees', 'hr_designations', 'hr_departments',
)


def _company_fk():
    return sa.ForeignKey('companies.id', ondelete='RESTRICT')


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing = set(inspector.get_table_names())

    company_columns = {column['name'] for column in inspector.get_columns('companies')}
    if 'gstin' not in company_columns:
        op.add_column('companies', sa.Column('gstin', sa.String(15), nullable=True))
    if 'state_code' not in company_columns:
        op.add_column('companies', sa.Column('state_code', sa.String(2), nullable=True))
    if 'address' not in company_columns:
        op.add_column('companies', sa.Column('address', sa.Text(), nullable=False, server_default=sa.text("''")))

    if 'hr_departments' not in existing:
        op.create_table(
            'hr_departments',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('company_id', sa.Integer(), _company_fk(), nullable=False),
            sa.Column('code', sa.String(30), nullable=False),
            sa.Column('name', sa.String(160), nullable=False),
            sa.Column('parent_department_id', sa.Integer(), sa.ForeignKey('hr_departments.id'), nullable=True),
            sa.Column('active', sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint('company_id', 'code', name='uq_hr_department_company_code'),
        )
        op.create_index('ix_hr_departments_company_id', 'hr_departments', ['company_id'])

    if 'hr_designations' not in existing:
        op.create_table(
            'hr_designations',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('company_id', sa.Integer(), _company_fk(), nullable=False),
            sa.Column('code', sa.String(30), nullable=False),
            sa.Column('name', sa.String(160), nullable=False),
            sa.Column('level', sa.String(30), nullable=False, server_default=sa.text("'individual_contributor'")),
            sa.Column('active', sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint('company_id', 'code', name='uq_hr_designation_company_code'),
        )
        op.create_index('ix_hr_designations_company_id', 'hr_designations', ['company_id'])

    if 'hr_employees' not in existing:
        op.create_table(
            'hr_employees',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('company_id', sa.Integer(), _company_fk(), nullable=False),
            sa.Column('employee_code', sa.String(30), nullable=False),
            sa.Column('first_name', sa.String(120), nullable=False),
            sa.Column('last_name', sa.String(120), nullable=False, server_default=sa.text("''")),
            sa.Column('email', sa.String(200), nullable=True),
            sa.Column('phone', sa.String(40), nullable=True),
            sa.Column('department_id', sa.Integer(), sa.ForeignKey('hr_departments.id'), nullable=True),
            sa.Column('designation_id', sa.Integer(), sa.ForeignKey('hr_designations.id'), nullable=True),
            sa.Column('joining_date', sa.Date(), nullable=False, server_default=sa.func.current_date()),
            sa.Column('date_of_birth', sa.Date(), nullable=True),
            sa.Column('pan', sa.String(10), nullable=True),
            sa.Column('uan', sa.String(12), nullable=True),
            sa.Column('pf_applicable', sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column('esi_applicable', sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column('status', sa.String(20), nullable=False, server_default=sa.text("'active'")),
            sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint('company_id', 'employee_code', name='uq_hr_employee_company_code'),
        )
        op.create_index('ix_hr_employees_company_id', 'hr_employees', ['company_id'])
        op.create_index('ix_hr_employees_status', 'hr_employees', ['status'])

    if 'hr_attendance' not in existing:
        op.create_table(
            'hr_attendance',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('company_id', sa.Integer(), _company_fk(), nullable=False),
            sa.Column('employee_id', sa.Integer(), sa.ForeignKey('hr_employees.id'), nullable=False),
            sa.Column('work_date', sa.Date(), nullable=False),
            sa.Column('status', sa.String(20), nullable=False, server_default=sa.text("'present'")),
            sa.Column('hours', sa.Numeric(6, 2), nullable=False, server_default=sa.text("8")),
            sa.Column('check_in', sa.String(10), nullable=True),
            sa.Column('check_out', sa.String(10), nullable=True),
            sa.Column('notes', sa.Text(), nullable=False, server_default=sa.text("''")),
            sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint('company_id', 'employee_id', 'work_date', name='uq_hr_attendance_company_employee_date'),
        )
        op.create_index('ix_hr_attendance_company_id', 'hr_attendance', ['company_id'])
        op.create_index('ix_hr_attendance_employee_id', 'hr_attendance', ['employee_id'])
        op.create_index('ix_hr_attendance_work_date', 'hr_attendance', ['work_date'])

    if 'hr_leave_balances' not in existing:
        op.create_table(
            'hr_leave_balances',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('company_id', sa.Integer(), _company_fk(), nullable=False),
            sa.Column('employee_id', sa.Integer(), sa.ForeignKey('hr_employees.id'), nullable=False),
            sa.Column('leave_type', sa.String(30), nullable=False),
            sa.Column('year', sa.Integer(), nullable=False),
            sa.Column('opening_balance', sa.Numeric(6, 2), nullable=False, server_default=sa.text("0")),
            sa.Column('used', sa.Numeric(6, 2), nullable=False, server_default=sa.text("0")),
            sa.Column('balance', sa.Numeric(6, 2), nullable=False, server_default=sa.text("0")),
            sa.Column('updated_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint('company_id', 'employee_id', 'leave_type', 'year',
                                name='uq_hr_leave_balance_company_employee_type_year'),
        )
        op.create_index('ix_hr_leave_balances_company_id', 'hr_leave_balances', ['company_id'])
        op.create_index('ix_hr_leave_balances_employee_id', 'hr_leave_balances', ['employee_id'])

    if 'hr_leave_requests' not in existing:
        op.create_table(
            'hr_leave_requests',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('company_id', sa.Integer(), _company_fk(), nullable=False),
            sa.Column('employee_id', sa.Integer(), sa.ForeignKey('hr_employees.id'), nullable=False),
            sa.Column('leave_type', sa.String(30), nullable=False),
            sa.Column('from_date', sa.Date(), nullable=False),
            sa.Column('to_date', sa.Date(), nullable=False),
            sa.Column('reason', sa.Text(), nullable=False, server_default=sa.text("''")),
            sa.Column('status', sa.String(20), nullable=False, server_default=sa.text("'pending'")),
            sa.Column('applied_on', sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.Column('decided_at', sa.DateTime(), nullable=True),
            sa.Column('approved_by', sa.String(120), nullable=True),
        )
        op.create_index('ix_hr_leave_requests_company_id', 'hr_leave_requests', ['company_id'])
        op.create_index('ix_hr_leave_requests_employee_id', 'hr_leave_requests', ['employee_id'])
        op.create_index('ix_hr_leave_requests_status', 'hr_leave_requests', ['status'])

    if 'hr_salary_structures' not in existing:
        op.create_table(
            'hr_salary_structures',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('company_id', sa.Integer(), _company_fk(), nullable=False),
            sa.Column('employee_id', sa.Integer(), sa.ForeignKey('hr_employees.id'), nullable=False),
            sa.Column('effective_from', sa.Date(), nullable=False, server_default=sa.func.current_date()),
            sa.Column('basic', sa.Numeric(18, 2), nullable=False, server_default=sa.text("0")),
            sa.Column('hra', sa.Numeric(18, 2), nullable=False, server_default=sa.text("0")),
            sa.Column('conveyance', sa.Numeric(18, 2), nullable=False, server_default=sa.text("0")),
            sa.Column('special_allowance', sa.Numeric(18, 2), nullable=False, server_default=sa.text("0")),
            sa.Column('other_allowances', sa.Numeric(18, 2), nullable=False, server_default=sa.text("0")),
            sa.Column('pf_applicable', sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column('esi_applicable', sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column('professional_tax', sa.Numeric(18, 2), nullable=False, server_default=sa.text("0")),
            sa.Column('income_tax', sa.Numeric(18, 2), nullable=False, server_default=sa.text("0")),
            sa.Column('active', sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column('updated_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint('company_id', 'employee_id', name='uq_hr_salary_structure_company_employee'),
        )
        op.create_index('ix_hr_salary_structures_company_id', 'hr_salary_structures', ['company_id'])
        op.create_index('ix_hr_salary_structures_employee_id', 'hr_salary_structures', ['employee_id'])

    if 'hr_payroll_runs' not in existing:
        op.create_table(
            'hr_payroll_runs',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('company_id', sa.Integer(), _company_fk(), nullable=False),
            sa.Column('period_start', sa.Date(), nullable=False),
            sa.Column('period_end', sa.Date(), nullable=False),
            sa.Column('period_label', sa.String(20), nullable=False),
            sa.Column('status', sa.String(20), nullable=False, server_default=sa.text("'draft'")),
            sa.Column('generated_by', sa.String(120), nullable=False, server_default=sa.text("'system'")),
            sa.Column('generated_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.Column('employee_count', sa.Integer(), nullable=False, server_default=sa.text("0")),
            sa.Column('total_gross', sa.Numeric(18, 2), nullable=False, server_default=sa.text("0")),
            sa.Column('total_deductions', sa.Numeric(18, 2), nullable=False, server_default=sa.text("0")),
            sa.Column('total_net', sa.Numeric(18, 2), nullable=False, server_default=sa.text("0")),
            sa.UniqueConstraint('company_id', 'period_start', 'period_end', name='uq_hr_payroll_run_company_period'),
        )
        op.create_index('ix_hr_payroll_runs_company_id', 'hr_payroll_runs', ['company_id'])
        op.create_index('ix_hr_payroll_runs_period_label', 'hr_payroll_runs', ['period_label'])

    if 'hr_payslips' not in existing:
        op.create_table(
            'hr_payslips',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('company_id', sa.Integer(), _company_fk(), nullable=False),
            sa.Column('payroll_run_id', sa.Integer(), sa.ForeignKey('hr_payroll_runs.id'), nullable=False),
            sa.Column('employee_id', sa.Integer(), sa.ForeignKey('hr_employees.id'), nullable=False),
            sa.Column('period_label', sa.String(20), nullable=False),
            sa.Column('basic', sa.Numeric(18, 2), nullable=False, server_default=sa.text("0")),
            sa.Column('hra', sa.Numeric(18, 2), nullable=False, server_default=sa.text("0")),
            sa.Column('conveyance', sa.Numeric(18, 2), nullable=False, server_default=sa.text("0")),
            sa.Column('special_allowance', sa.Numeric(18, 2), nullable=False, server_default=sa.text("0")),
            sa.Column('other_allowances', sa.Numeric(18, 2), nullable=False, server_default=sa.text("0")),
            sa.Column('gross', sa.Numeric(18, 2), nullable=False, server_default=sa.text("0")),
            sa.Column('pf_employee', sa.Numeric(18, 2), nullable=False, server_default=sa.text("0")),
            sa.Column('pf_employer', sa.Numeric(18, 2), nullable=False, server_default=sa.text("0")),
            sa.Column('esi_employee', sa.Numeric(18, 2), nullable=False, server_default=sa.text("0")),
            sa.Column('esi_employer', sa.Numeric(18, 2), nullable=False, server_default=sa.text("0")),
            sa.Column('professional_tax', sa.Numeric(18, 2), nullable=False, server_default=sa.text("0")),
            sa.Column('income_tax', sa.Numeric(18, 2), nullable=False, server_default=sa.text("0")),
            sa.Column('total_deductions', sa.Numeric(18, 2), nullable=False, server_default=sa.text("0")),
            sa.Column('net_pay', sa.Numeric(18, 2), nullable=False, server_default=sa.text("0")),
            sa.Column('components_json', sa.Text(), nullable=False, server_default=sa.text("'{}'")),
            sa.Column('status', sa.String(20), nullable=False, server_default=sa.text("'generated'")),
            sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint('payroll_run_id', 'employee_id', name='uq_hr_payslip_run_employee'),
        )
        op.create_index('ix_hr_payslips_company_id', 'hr_payslips', ['company_id'])
        op.create_index('ix_hr_payslips_payroll_run_id', 'hr_payslips', ['payroll_run_id'])
        op.create_index('ix_hr_payslips_employee_id', 'hr_payslips', ['employee_id'])

    if 'hr_expense_claims' not in existing:
        op.create_table(
            'hr_expense_claims',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('company_id', sa.Integer(), _company_fk(), nullable=False),
            sa.Column('employee_id', sa.Integer(), sa.ForeignKey('hr_employees.id'), nullable=False),
            sa.Column('claim_date', sa.Date(), nullable=False, server_default=sa.func.current_date()),
            sa.Column('category', sa.String(60), nullable=False, server_default=sa.text("'general'")),
            sa.Column('amount', sa.Numeric(18, 2), nullable=False),
            sa.Column('description', sa.Text(), nullable=False, server_default=sa.text("''")),
            sa.Column('status', sa.String(20), nullable=False, server_default=sa.text("'pending'")),
            sa.Column('approved_by', sa.String(120), nullable=True),
            sa.Column('approved_at', sa.DateTime(), nullable=True),
            sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
        )
        op.create_index('ix_hr_expense_claims_company_id', 'hr_expense_claims', ['company_id'])
        op.create_index('ix_hr_expense_claims_status', 'hr_expense_claims', ['status'])

    if 'project_time_entries' not in existing:
        op.create_table(
            'project_time_entries',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('company_id', sa.Integer(), _company_fk(), nullable=False),
            sa.Column('project_id', sa.Integer(), sa.ForeignKey('projects.id'), nullable=False),
            sa.Column('employee_id', sa.Integer(), sa.ForeignKey('hr_employees.id'), nullable=True),
            sa.Column('task_id', sa.Integer(), sa.ForeignKey('project_tasks.id'), nullable=True),
            sa.Column('work_date', sa.Date(), nullable=False),
            sa.Column('hours', sa.Numeric(6, 2), nullable=False),
            sa.Column('description', sa.Text(), nullable=False, server_default=sa.text("''")),
            sa.Column('billable', sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column('hourly_rate', sa.Numeric(18, 2), nullable=False, server_default=sa.text("0")),
            sa.Column('hourly_cost', sa.Numeric(18, 2), nullable=False, server_default=sa.text("0")),
            sa.Column('amount', sa.Numeric(18, 2), nullable=False, server_default=sa.text("0")),
            sa.Column('cost', sa.Numeric(18, 2), nullable=False, server_default=sa.text("0")),
            sa.Column('status', sa.String(20), nullable=False, server_default=sa.text("'recorded'")),
            sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
        )
        op.create_index('ix_project_time_entries_company_id', 'project_time_entries', ['company_id'])
        op.create_index('ix_project_time_entries_project_id', 'project_time_entries', ['project_id'])
        op.create_index('ix_project_time_entries_work_date', 'project_time_entries', ['work_date'])


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing = set(inspector.get_table_names())
    for table in NEW_TABLES:
        if table in existing:
            op.drop_table(table)

    company_columns = {column['name'] for column in sa.inspect(bind).get_columns('companies')}
    if 'address' in company_columns:
        op.drop_column('companies', 'address')
    if 'state_code' in company_columns:
        op.drop_column('companies', 'state_code')
    if 'gstin' in company_columns:
        op.drop_column('companies', 'gstin')
