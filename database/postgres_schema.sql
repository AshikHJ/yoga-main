-- =========================================================
-- KI.AI — AI-Powered Yoga & Posture Intelligence
-- Production Managed PostgreSQL Schema (Supabase / Render)
-- =========================================================

CREATE TABLE IF NOT EXISTS users (
    id SERIAL PRIMARY KEY,
    name TEXT NOT NULL,
    email TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    age INTEGER DEFAULT 25,
    experience TEXT NOT NULL DEFAULT 'Beginner',
    goal TEXT NOT NULL DEFAULT 'General Fitness',
    avatar_url TEXT,
    is_admin INTEGER DEFAULT 0,
    role TEXT NOT NULL DEFAULT 'customer',
    google_id TEXT,
    auth_provider TEXT DEFAULT 'local',
    email_verified INTEGER NOT NULL DEFAULT 0,
    is_active INTEGER NOT NULL DEFAULT 1,
    is_suspended INTEGER NOT NULL DEFAULT 0,
    suspended_reason TEXT,
    totp_secret TEXT,
    totp_enabled INTEGER NOT NULL DEFAULT 0,
    backup_codes_json TEXT,
    phone TEXT DEFAULT '',
    terms_accepted_at TIMESTAMP,
    show_online_presence INTEGER NOT NULL DEFAULT 1,
    last_seen_at TIMESTAMP,
    last_login_at TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS user_profiles (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    bio TEXT DEFAULT '',
    location TEXT DEFAULT '',
    preferred_language TEXT NOT NULL DEFAULT 'en',
    mobility_limitations TEXT DEFAULT '',
    body_proportions_note TEXT DEFAULT '',
    experience_years DOUBLE PRECISION DEFAULT 0.0,
    daily_goal_minutes INTEGER DEFAULT 20,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS auth_sessions (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    device_name TEXT NOT NULL DEFAULT 'Web Browser',
    user_agent TEXT,
    ip_hash TEXT,
    remember_me INTEGER NOT NULL DEFAULT 0,
    is_revoked INTEGER NOT NULL DEFAULT 0,
    expires_at TIMESTAMP NOT NULL,
    last_active_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS auth_tokens (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token_hash TEXT NOT NULL UNIQUE,
    token_type TEXT NOT NULL,
    expires_at TIMESTAMP NOT NULL,
    used_at TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS poses (
    id SERIAL PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    sanskrit_name TEXT,
    category TEXT NOT NULL,
    difficulty TEXT NOT NULL,
    goal TEXT NOT NULL,
    description TEXT,
    benefits TEXT,
    instructions TEXT,
    precautions TEXT,
    image_path TEXT,
    figure_path TEXT,
    photo_webp_path TEXT,
    target_muscles TEXT,
    breathing_instructions TEXT,
    common_mistakes TEXT,
    contraindications TEXT,
    beginner_modifications TEXT,
    advanced_variations TEXT,
    hold_duration INTEGER DEFAULT 20,
    is_custom INTEGER DEFAULT 0,
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS pose_rules (
    id SERIAL PRIMARY KEY,
    pose_id INTEGER NOT NULL REFERENCES poses(id) ON DELETE CASCADE,
    joint_name TEXT NOT NULL,
    target_angle DOUBLE PRECISION NOT NULL,
    min_angle DOUBLE PRECISION NOT NULL,
    max_angle DOUBLE PRECISION NOT NULL,
    tolerance DOUBLE PRECISION NOT NULL DEFAULT 15.0,
    weight DOUBLE PRECISION NOT NULL DEFAULT 15.0,
    feedback_message TEXT
);

CREATE TABLE IF NOT EXISTS yoga_routines (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_by_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    title TEXT NOT NULL,
    goal TEXT NOT NULL DEFAULT 'General Fitness',
    level TEXT NOT NULL DEFAULT 'Beginner',
    focus_area TEXT NOT NULL DEFAULT 'Full Body',
    time_of_day TEXT NOT NULL DEFAULT 'anytime',
    duration_minutes INTEGER NOT NULL DEFAULT 20,
    exercises_json TEXT NOT NULL,
    is_custom INTEGER NOT NULL DEFAULT 1,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS practice_sessions (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    pose_id INTEGER NOT NULL REFERENCES poses(id) ON DELETE CASCADE,
    start_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    end_time TIMESTAMP,
    duration INTEGER NOT NULL DEFAULT 0,
    average_score DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    final_score DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    hold_duration INTEGER NOT NULL DEFAULT 0,
    corrections_count INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS pose_performance_records (
    id SERIAL PRIMARY KEY,
    session_id INTEGER REFERENCES practice_sessions(id) ON DELETE SET NULL,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    pose_id INTEGER NOT NULL REFERENCES poses(id) ON DELETE CASCADE,
    accuracy_score DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    symmetry_score DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    stability_score DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    balance_score DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    hold_seconds DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    tracking_confidence DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    mistakes_json TEXT DEFAULT '[]',
    teacher_guided INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS daily_activity (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    activity_date TEXT NOT NULL,
    sessions_count INTEGER NOT NULL DEFAULT 0,
    total_minutes DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    avg_accuracy DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    best_score DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    goal_met INTEGER NOT NULL DEFAULT 0,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(user_id, activity_date)
);

CREATE TABLE IF NOT EXISTS personal_goals (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    goal_type TEXT NOT NULL DEFAULT 'consistency',
    target_value DOUBLE PRECISION NOT NULL DEFAULT 5.0,
    current_value DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    unit TEXT NOT NULL DEFAULT 'sessions',
    deadline TEXT,
    status TEXT NOT NULL DEFAULT 'active',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS feedback (
    id SERIAL PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES practice_sessions(id) ON DELETE CASCADE,
    body_part TEXT NOT NULL,
    message TEXT NOT NULL,
    accuracy DOUBLE PRECISION NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS custom_pose_templates (
    id SERIAL PRIMARY KEY,
    pose_id INTEGER NOT NULL UNIQUE REFERENCES poses(id) ON DELETE CASCADE,
    reference_data TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS user_preferences (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    goal TEXT NOT NULL DEFAULT 'General Fitness',
    level TEXT NOT NULL DEFAULT 'Beginner',
    duration_minutes INTEGER NOT NULL DEFAULT 20,
    focus_area TEXT NOT NULL DEFAULT 'Full Body',
    voice_enabled INTEGER NOT NULL DEFAULT 1,
    voice_speed DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    onboarding_completed INTEGER NOT NULL DEFAULT 0,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS session_plans (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    level TEXT NOT NULL,
    goal TEXT NOT NULL,
    duration_minutes INTEGER NOT NULL,
    focus TEXT NOT NULL,
    plan_json TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS guided_session_logs (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    session_plan_id TEXT,
    level TEXT NOT NULL,
    duration_seconds INTEGER NOT NULL DEFAULT 0,
    avg_accuracy DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    completed_poses INTEGER NOT NULL DEFAULT 0,
    total_poses INTEGER NOT NULL DEFAULT 0,
    best_pose TEXT,
    weakest_joint TEXT,
    status TEXT NOT NULL DEFAULT 'completed',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS coach_conversations (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    message TEXT NOT NULL,
    intent TEXT,
    context_json TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS ai_conversations (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL DEFAULT 'Yoga Coaching Chat',
    language TEXT NOT NULL DEFAULT 'en',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS ai_conversation_messages (
    id SERIAL PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES ai_conversations(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    provider TEXT DEFAULT 'local',
    model TEXT DEFAULT '',
    intent TEXT DEFAULT 'general',
    tool_calls_json TEXT DEFAULT '[]',
    metadata_json TEXT DEFAULT '{}',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS customer_memory_preferences (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    memory_consent INTEGER NOT NULL DEFAULT 0,
    store_discomfort_notes INTEGER NOT NULL DEFAULT 1,
    preferred_language TEXT NOT NULL DEFAULT 'en',
    voice_gender TEXT NOT NULL DEFAULT 'female',
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS customer_memories (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    memory_key TEXT NOT NULL,
    memory_value TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'preference',
    source TEXT NOT NULL DEFAULT 'kiki',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(user_id, memory_key)
);

CREATE TABLE IF NOT EXISTS yoga_teacher_profiles (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
    full_name TEXT NOT NULL,
    photo_url TEXT DEFAULT '',
    verified_email TEXT NOT NULL,
    phone TEXT DEFAULT '',
    contact_public_consent INTEGER NOT NULL DEFAULT 0,
    location TEXT DEFAULT '',
    languages_json TEXT NOT NULL DEFAULT '["English"]',
    specialization TEXT NOT NULL DEFAULT 'Hatha & Alignment',
    years_experience INTEGER NOT NULL DEFAULT 0,
    qualifications TEXT NOT NULL DEFAULT '',
    certifications TEXT NOT NULL DEFAULT '',
    private_cert_path TEXT DEFAULT '',
    phone_verified INTEGER NOT NULL DEFAULT 0,
    email_verified_contact INTEGER NOT NULL DEFAULT 0,
    bio TEXT NOT NULL DEFAULT '',
    online_available INTEGER NOT NULL DEFAULT 1,
    offline_available INTEGER NOT NULL DEFAULT 0,
    consultation_available INTEGER NOT NULL DEFAULT 1,
    consultation_price TEXT DEFAULT 'Free / Discuss directly',
    verification_status TEXT NOT NULL DEFAULT 'PENDING',
    rejection_reason TEXT DEFAULT '',
    verified_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    verified_at TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS teacher_availability (
    id SERIAL PRIMARY KEY,
    teacher_id INTEGER NOT NULL REFERENCES yoga_teacher_profiles(id) ON DELETE CASCADE,
    day_of_week TEXT NOT NULL,
    start_time TEXT NOT NULL,
    end_time TEXT NOT NULL,
    mode TEXT NOT NULL DEFAULT 'online',
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS customer_teacher_conversations (
    id SERIAL PRIMARY KEY,
    customer_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    teacher_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'active',
    last_message_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    customer_typing_at TIMESTAMP,
    teacher_typing_at TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(customer_id, teacher_id)
);

CREATE TABLE IF NOT EXISTS shared_performance_reports (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    teacher_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    report_json TEXT NOT NULL,
    consent_granted INTEGER NOT NULL DEFAULT 1,
    revoked_at TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS direct_messages (
    id SERIAL PRIMARY KEY,
    conversation_id INTEGER NOT NULL REFERENCES customer_teacher_conversations(id) ON DELETE CASCADE,
    sender_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    body TEXT NOT NULL,
    attachment_url TEXT DEFAULT '',
    attachment_name TEXT DEFAULT '',
    shared_report_id INTEGER REFERENCES shared_performance_reports(id) ON DELETE SET NULL,
    is_read INTEGER NOT NULL DEFAULT 0,
    read_at TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS notifications (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    type TEXT NOT NULL DEFAULT 'system',
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    link_view TEXT DEFAULT 'home',
    is_read INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS appointment_bookings (
    id SERIAL PRIMARY KEY,
    customer_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    teacher_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    scheduled_at TEXT NOT NULL,
    duration_minutes INTEGER NOT NULL DEFAULT 30,
    mode TEXT NOT NULL DEFAULT 'online',
    notes TEXT DEFAULT '',
    status TEXT NOT NULL DEFAULT 'requested',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS conversation_reports (
    id SERIAL PRIMARY KEY,
    conversation_id INTEGER NOT NULL REFERENCES customer_teacher_conversations(id) ON DELETE CASCADE,
    reporter_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    reported_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    reason TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    admin_notes TEXT DEFAULT '',
    reviewed_by INTEGER,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS security_events (
    id SERIAL PRIMARY KEY,
    user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    event_type TEXT NOT NULL,
    severity TEXT NOT NULL DEFAULT 'info',
    ip_hash TEXT DEFAULT '',
    endpoint TEXT DEFAULT '',
    details_json TEXT DEFAULT '{}',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id SERIAL PRIMARY KEY,
    actor_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    actor_role TEXT NOT NULL DEFAULT 'system',
    action TEXT NOT NULL,
    target_type TEXT DEFAULT '',
    target_id TEXT DEFAULT '',
    details_json TEXT DEFAULT '{}',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS user_consent_records (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    consent_type TEXT NOT NULL,
    granted INTEGER NOT NULL DEFAULT 0,
    ip_hash TEXT DEFAULT '',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS api_usage_logs (
    id SERIAL PRIMARY KEY,
    user_id INTEGER,
    endpoint TEXT NOT NULL,
    method TEXT NOT NULL DEFAULT 'GET',
    status_code INTEGER NOT NULL DEFAULT 200,
    latency_ms DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    provider TEXT DEFAULT '',
    tokens_used INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS schema_migrations (
    version TEXT PRIMARY KEY,
    description TEXT NOT NULL,
    applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS subscriptions (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    plan TEXT NOT NULL DEFAULT 'FREE',
    status TEXT NOT NULL DEFAULT 'FREE',
    provider TEXT NOT NULL DEFAULT 'razorpay',
    provider_customer_id TEXT,
    provider_subscription_id TEXT,
    start_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    end_date TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS payments (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    subscription_id INTEGER REFERENCES subscriptions(id) ON DELETE SET NULL,
    provider TEXT NOT NULL DEFAULT 'razorpay',
    order_id TEXT NOT NULL,
    payment_id TEXT,
    amount INTEGER NOT NULL DEFAULT 0,
    currency TEXT NOT NULL DEFAULT 'INR',
    status TEXT NOT NULL DEFAULT 'created',
    signature TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS beta_waitlist (
    id SERIAL PRIMARY KEY,
    email TEXT NOT NULL,
    program TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(email, program)
);

CREATE TABLE IF NOT EXISTS rate_limits (
    id SERIAL PRIMARY KEY,
    bucket_key TEXT NOT NULL,
    hit_ts DOUBLE PRECISION NOT NULL
);

CREATE TABLE IF NOT EXISTS teacher_reviews (
    id SERIAL PRIMARY KEY,
    teacher_profile_id INTEGER NOT NULL REFERENCES yoga_teacher_profiles(id) ON DELETE CASCADE,
    customer_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    rating INTEGER NOT NULL,
    review_text TEXT DEFAULT '',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(teacher_profile_id, customer_id)
);

CREATE INDEX IF NOT EXISTS idx_rate_limits_bucket ON rate_limits(bucket_key, hit_ts);
CREATE INDEX IF NOT EXISTS idx_teacher_reviews_profile ON teacher_reviews(teacher_profile_id);

CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);
CREATE INDEX IF NOT EXISTS idx_users_role ON users(role);
CREATE INDEX IF NOT EXISTS idx_auth_sessions_user ON auth_sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_auth_tokens_user ON auth_tokens(user_id);
CREATE INDEX IF NOT EXISTS idx_poses_category ON poses(category);
CREATE INDEX IF NOT EXISTS idx_poses_difficulty ON poses(difficulty);
CREATE INDEX IF NOT EXISTS idx_poses_goal ON poses(goal);
CREATE INDEX IF NOT EXISTS idx_pose_rules_pose_id ON pose_rules(pose_id);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON practice_sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_sessions_pose ON practice_sessions(pose_id);
CREATE INDEX IF NOT EXISTS idx_sessions_created ON practice_sessions(created_at);
CREATE INDEX IF NOT EXISTS idx_perf_records_user ON pose_performance_records(user_id);
CREATE INDEX IF NOT EXISTS idx_perf_records_pose ON pose_performance_records(pose_id);
CREATE INDEX IF NOT EXISTS idx_daily_activity_user_date ON daily_activity(user_id, activity_date);
CREATE INDEX IF NOT EXISTS idx_guided_logs_user ON guided_session_logs(user_id);
CREATE INDEX IF NOT EXISTS idx_coach_conv_user ON coach_conversations(user_id);
CREATE INDEX IF NOT EXISTS idx_ai_conv_user ON ai_conversations(user_id);
CREATE INDEX IF NOT EXISTS idx_ai_msg_conv ON ai_conversation_messages(conversation_id);
CREATE INDEX IF NOT EXISTS idx_teachers_status ON yoga_teacher_profiles(verification_status);
CREATE INDEX IF NOT EXISTS idx_dm_conv ON direct_messages(conversation_id);
CREATE INDEX IF NOT EXISTS idx_notifications_user ON notifications(user_id, is_read);
CREATE INDEX IF NOT EXISTS idx_bookings_teacher ON appointment_bookings(teacher_id);
CREATE INDEX IF NOT EXISTS idx_bookings_customer ON appointment_bookings(customer_id);
CREATE INDEX IF NOT EXISTS idx_security_events_created ON security_events(created_at);
CREATE INDEX IF NOT EXISTS idx_audit_logs_created ON audit_logs(created_at);
CREATE INDEX IF NOT EXISTS idx_api_usage_created ON api_usage_logs(created_at);
CREATE INDEX IF NOT EXISTS idx_subscriptions_user ON subscriptions(user_id);
CREATE INDEX IF NOT EXISTS idx_subscriptions_status ON subscriptions(status);
CREATE INDEX IF NOT EXISTS idx_payments_user ON payments(user_id);
CREATE INDEX IF NOT EXISTS idx_payments_order ON payments(order_id);
CREATE INDEX IF NOT EXISTS idx_payments_payment ON payments(payment_id);

-- Recommended Row-Level Security (RLS) policies when hosted on Supabase PostgreSQL:
-- ALTER TABLE practice_sessions ENABLE ROW LEVEL SECURITY;
-- ALTER TABLE direct_messages ENABLE ROW LEVEL SECURITY;
-- ALTER TABLE customer_memories ENABLE ROW LEVEL SECURITY;
-- Application accesses PostgreSQL via least-privilege service role with strict server-side user_id isolation.
