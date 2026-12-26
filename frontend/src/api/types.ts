export type Role = 'admin' | 'user';

export interface User {
  id: number;
  email: string;
  full_name: string;
  role: Role;
  is_active: boolean;
  created_at?: string | null;
  updated_at?: string | null;
}

export interface AccountSimple {
  id: number;
  name: string;
  login?: string;
  external_id?: string;
  status?: string;
  last_synced_at?: string | null;
}

export interface MetricMeta {
  key: string;
  label: string;
  unit: string;
  kind?: string;
  precision: number;
  higher_is_better?: boolean | null;
  description?: string;
}

export interface MetaResponse {
  accounts: AccountSimple[];
  attribution_models: Array<{ key: string; label: string }>;
  slice_groups: Array<{
    key: string;
    label: string;
    description: string;
    dimensions: string[];
    availability: string;
  }>;
  report_groupings?: ReportGroupingMeta[];
  max_groupings?: number;
  metrics: Record<string, MetricMeta>;
  dashboard_kpis: string[];
  report_metrics: string[];
  weekly_metrics: string[];
  chart_metrics: string[];
  base_presets: Array<{ key: string; label: string }>;
  limits: { max_period_days: number };
  today: string;
  yesterday: string;
  min_date: string;
  max_date: string;
  demo_mode: boolean;
  oauth_configured: boolean;
}

export interface PeriodInfo {
  preset?: string;
  start: string;
  end: string;
  label: string;
  days: number;
  is_last_completed_week?: boolean;
}

export interface BaseInfo {
  key: string;
  label: string;
  start: string;
  end: string;
  days: number;
  kind?: string;
  month_label?: string;
  short_label?: string;
}

export type Direction = 'up' | 'down' | 'flat' | 'none';

export interface DeltaInfo {
  current?: number | null;
  base?: number | null;
  base_value?: number | null;
  change_abs: number | null;
  change_pct: number | null;
  direction: Direction;
  base_zero?: boolean;
  base_negative?: boolean;
  significant?: boolean;
}

export interface KpiBaseDelta {
  key: string;
  label: string;
  base_value: number | null;
  change_abs: number | null;
  change_pct: number | null;
  direction: Direction;
  base_zero: boolean;
  base_negative: boolean;
  significant: boolean;
}

export interface KpiItem {
  key: string;
  label: string;
  unit: string;
  precision: number;
  higher_is_better: boolean | null;
  description: string;
  current: number | null;
  bases: KpiBaseDelta[];
}

export interface ChartPoint {
  date: string;
  label: string;
  value: number | null;
}

export interface ChartData {
  key: string;
  label: string;
  unit: string;
  precision: number;
  series: ChartPoint[];
  base_key: string;
  base_label: string;
  base_series: ChartPoint[];
}

export interface DashboardData {
  account: { id: number; name: string; login?: string };
  accounts: Array<{ id: number; name: string }>;
  period: PeriodInfo;
  bases: BaseInfo[];
  model: string;
  model_label: string;
  kpis: KpiItem[];
  charts: ChartData[];
  metrics_meta: Record<string, MetricMeta>;
  demo_mode: boolean;
  generated_at: string;
}

export interface CampaignBaseValues {
  key: string;
  label: string;
  start: string;
  end: string;
  days: number;
  values: Record<string, number | null>;
  deltas: Record<string, DeltaInfo>;
}

export interface CampaignRow {
  campaign_ext: string;
  campaign_name: string;
  values: Record<string, number | null>;
  bases: CampaignBaseValues[];
}

export interface PaginationInfo {
  page: number;
  page_size: number;
  total: number;
  total_pages: number;
}

export interface CampaignReport {
  period: PeriodInfo;
  bases: BaseInfo[];
  model: string;
  model_label?: string;
  metric_keys: string[];
  metrics_meta: Record<string, MetricMeta>;
  rows: CampaignRow[];
  pagination: PaginationInfo;
  sort: string;
  order: 'asc' | 'desc';
  search: string;
  account?: { id: number; name: string };
}

export type ReportGroupingKey = 'campaign' | 'group' | 'ad';

export interface ReportGroupingMeta {
  key: string;
  label: string;
  description: string;
  scope: 'full' | 'direct';
}

export interface GroupedReportNode {
  key: string;
  grouping: string;
  grouping_label: string;
  value: string;
  label: string;
  level: number;
  path: string[];
  values: Record<string, number | null>;
  bases: CampaignBaseValues[];
  children: GroupedReportNode[];
  has_children: boolean;
}

export interface GroupedReport {
  period: PeriodInfo;
  bases: BaseInfo[];
  model: string;
  model_label?: string;
  groupings: ReportGroupingMeta[];
  grouping_keys: string[];
  metric_scope: 'full' | 'direct';
  note: string | null;
  metric_keys: string[];
  metrics_meta: Record<string, MetricMeta>;
  rows: GroupedReportNode[];
  pagination: PaginationInfo;
  sort: string;
  order: 'asc' | 'desc';
  search: string;
  total_nodes: number;
  account?: { id: number; name: string };
}

export interface CampaignDetailItem {
  ext: string;
  name: string;
  level: 'group' | 'ad';
  values: Record<string, number | null>;
  bases: Array<{
    key: string;
    label: string;
    values: Record<string, number | null>;
    deltas: Record<string, DeltaInfo>;
  }>;
  ads?: CampaignDetailItem[];
}

export interface CampaignDetail {
  campaign_ext: string;
  campaign_name: string;
  metrics: string[];
  metrics_meta: Record<string, MetricMeta>;
  groups: CampaignDetailItem[];
  note: string;
  period: PeriodInfo;
  bases: BaseInfo[];
}

export interface SliceRow {
  key: string;
  dimensions: Record<string, string>;
  values: Record<string, number | null>;
  bases: Array<{
    key: string;
    label: string;
    values: Record<string, number | null> | null;
    deltas: Record<string, DeltaInfo>;
  }>;
}

export interface SliceReport {
  period: PeriodInfo;
  slices: string[];
  dimensions: Array<{ key: string; label: string }>;
  model: string;
  model_label?: string;
  metric_scope: 'full' | 'direct';
  metric_keys: string[];
  metrics_meta: Record<string, MetricMeta>;
  bases: BaseInfo[];
  rows: SliceRow[];
  warnings: string[];
  truncated?: boolean;
  note: string | null;
  slice_groups: MetaResponse['slice_groups'];
  account?: { id: number; name: string };
}

export interface AssociatedSource {
  source: string;
  conversions: number;
}

export interface AssociatedRow {
  campaign_ext: string;
  campaign_name: string;
  associated_conversions: number;
  associated_visitors: number;
  direct_conversions: number;
  total_conversions: number;
  share_pct: number;
  sources: AssociatedSource[];
  primary_source: string;
  goals: Record<string, number>;
}

export interface AssociatedReport {
  period: PeriodInfo;
  model: string;
  model_label?: string;
  rows: AssociatedRow[];
  totals: {
    associated_conversions: number;
    associated_visitors: number;
    direct_conversions: number;
    share_pct: number;
  };
  methodology: string;
  account?: { id: number; name: string };
}

export type Severity = 'critical' | 'warning' | 'positive';

export interface InsightMetric {
  key: string;
  label: string;
  value: number | null;
  base_value: number | null;
  change_abs?: number | null;
  change_pct?: number | null;
  unit?: string;
  formatted?: string;
  formatted_base?: string;
  formatted_change?: string;
}

export interface InsightItem {
  id: number;
  account_id: number;
  rule_code: string;
  severity: Severity;
  entity_type: 'account' | 'campaign';
  entity_name: string;
  entity_ref: string;
  period_start: string;
  period_end: string;
  base_key: string;
  base_start: string | null;
  base_end: string | null;
  title: string;
  explanation: string;
  metrics: InsightMetric[];
  recommendation: string;
  times_seen: number;
  first_detected_at: string | null;
  last_detected_at: string | null;
  is_active: boolean;
}

export interface InsightsResponse {
  account: { id: number; name: string };
  items: InsightItem[];
  counts: { critical: number; warning: number; positive: number; total: number };
}

export interface WeeklySegment {
  text: string;
  emphasis: 'strong' | Severity | null;
}

export interface WeeklyParagraph {
  segments: WeeklySegment[];
}

export interface WeeklyAttentionItem {
  id: string;
  scope: 'account' | 'campaign';
  campaign_ext: string;
  campaign_name: string;
  metric: string;
  label: string;
  severity: Severity;
  direction: Direction;
  base_key: string;
  base_label: string;
  change_pct: number | null;
  current_value: number | null;
  base_value: number | null;
  value_text: string;
  base_text: string;
  summary: string;
  entity: string;
}

export interface WeeklyDeviation {
  scope: 'account' | 'campaign';
  campaign_ext: string;
  campaign_name: string;
  metric: string;
  label: string;
  base_key: string;
  base_label: string;
  base_value: number | null;
  current_value: number | null;
  change_abs: number | null;
  change_pct: number | null;
  direction: Direction;
  severity: Severity;
  unit: string;
}

export interface WeeklySummaryData {
  id?: number;
  account_id?: number;
  account?: { id: number; name: string };
  model: string;
  model_label?: string;
  period: PeriodInfo;
  bases: BaseInfo[];
  attention: WeeklyAttentionItem[];
  attention_total?: number;
  paragraphs: WeeklyParagraph[];
  campaigns: Array<{ campaign_ext: string; campaign_name: string; significant_metrics: string[] }>;
  deviations: WeeklyDeviation[];
  text: string;
  generated_at?: string | null;
}

export interface AccountItem {
  id: number;
  external_id: string;
  name: string;
  login: string;
  currency: string;
  status: string;
  connection_status: string;
  connection_login: string;
  last_synced_at: string | null;
  created_at: string | null;
}

export interface CounterItem {
  id: number;
  external_id: string;
  name: string;
  site: string;
  status: string;
  linked_account_id: number | null;
  last_synced_at: string | null;
}

export interface AccountsResponse {
  accounts: AccountItem[];
  counters: CounterItem[];
  oauth: { demo_mode: boolean; configured: boolean };
}

export interface OAuthStatusResponse {
  configured: boolean;
  demo_mode: boolean;
  providers: Array<{ key: string; label: string }>;
  connections: Array<{
    id: number;
    provider: string;
    yandex_login: string;
    status: string;
    last_error: string | null;
    updated_at: string | null;
  }>;
}

export interface SyncStep {
  key: string;
  label: string;
  progress: number;
  status: 'pending' | 'running' | 'failed' | string;
}

export interface SyncRun {
  id: number;
  account_id: number | null;
  job_type: 'initial' | 'daily' | 'manual' | 'full_reload' | string;
  status: 'queued' | 'running' | 'success' | 'failed' | string;
  progress: number;
  stage: string;
  period_start: string | null;
  period_end: string | null;
  error_message: string | null;
  attempts: number;
  created_by: number | null;
  created_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  details: { steps?: SyncStep[]; rows?: Record<string, number>; source?: string };
}

export interface SyncStatusResponse {
  running: SyncRun | null;
  active: boolean;
  last_run: SyncRun | null;
  last_success: SyncRun | null;
  last_failed: SyncRun | null;
  accounts: Array<{ id: number; name: string; last_synced_at: string | null }>;
  counters: Array<{ id: number; name: string; last_synced_at: string | null }>;
  server_time: string;
}

export interface ApiTokenItem {
  id: number;
  name: string;
  token_prefix: string;
  created_by: string | null;
  created_at: string | null;
  last_used_at: string | null;
  revoked_at: string | null;
  is_active: boolean;
  status: 'active' | 'revoked';
  request_count: number;
}

export interface ApiTokenUsageItem {
  id: number;
  token_id: number;
  token_name: string;
  method: string;
  path: string;
  status_code: number;
  created_at: string | null;
}

export interface ApiTokensResponse {
  tokens: ApiTokenItem[];
  usage: ApiTokenUsageItem[];
  rate_limit_per_minute: number;
}
