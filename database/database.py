"""
Database Manager for KI.AI — AI-Powered Yoga & Posture Intelligence.
Provides thread-safe SQLite operations, automated schema initialization,
user authentication, profile management, JSON pose seeding, and full CRUD helpers.
"""

import hashlib
import hmac
import json
import logging
import re
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from config import settings
from database.db_adapter import DatabaseAdapter
from database.migrations import get_migration_status, run_migrations, sync_table_sequence
from database.repositories import ProductionRepositoriesMixin

logger = logging.getLogger(__name__)
_DUMMY_AUTH_HASH: Optional[str] = None


def _get_dummy_auth_hash() -> str:
    global _DUMMY_AUTH_HASH
    if _DUMMY_AUTH_HASH is None:
        _DUMMY_AUTH_HASH = hash_password("ki_constant_time_dummy_verify_2026")
    return _DUMMY_AUTH_HASH


def validate_password_strength(password: str, min_length: int = 8) -> Tuple[bool, str]:
    """Validates password complexity without arbitrary character bans."""
    pw = str(password or "")
    if len(pw) < min_length:
        return False, f"Password must be at least {min_length} characters."
    if not re.search(r"[A-Za-z]", pw) or not re.search(r"\d", pw):
        return False, "Password must include at least one letter and one number."
    return True, ""


def hash_password(password: str) -> str:
    """Generates a secure password hash using Argon2id with PBKDF2/SHA fallback."""
    clean_pw = password.strip()
    try:
        from argon2 import PasswordHasher
        ph = PasswordHasher()
        return ph.hash(clean_pw)
    except Exception:
        try:
            from werkzeug.security import generate_password_hash
            return generate_password_hash(clean_pw, method="pbkdf2:sha256:600000")
        except Exception:
            return hashlib.sha256(clean_pw.encode("utf-8")).hexdigest()


def verify_and_rehash_password(stored_hash: str, password: str) -> Tuple[bool, Optional[str]]:
    """
    Cryptographically verifies password against stored hash with zero-downtime migration.
    Supports:
      1. Modern Argon2id ($argon2id$...)
      2. Werkzeug PBKDF2 / scrypt (pbkdf2:, scrypt:) -> auto-upgrades to Argon2id
      3. Legacy 64-char SHA-256 hex -> auto-upgrades to Argon2id upon verified login
    
    Returns:
      (is_valid: bool, upgraded_hash: Optional[str])
    """
    if not stored_hash or not password:
        return False, None

    clean_pw = password.strip()

    # 1. Argon2id verification
    if stored_hash.startswith("$argon2"):
        try:
            from argon2 import PasswordHasher
            ph = PasswordHasher()
            ph.verify(stored_hash, clean_pw)
            return True, None
        except Exception:
            return False, None

    # 2. Werkzeug verification
    if stored_hash.startswith("scrypt:") or stored_hash.startswith("pbkdf2:"):
        try:
            from werkzeug.security import check_password_hash
            if check_password_hash(stored_hash, clean_pw):
                return True, hash_password(clean_pw)
        except Exception:
            pass
        return False, None

    # 3. Legacy SHA-256 verification and seamless upgrade
    legacy_hex = hashlib.sha256(clean_pw.encode("utf-8")).hexdigest()
    if hmac.compare_digest(stored_hash, legacy_hex):
        return True, hash_password(clean_pw)

    return False, None


class Database(ProductionRepositoriesMixin):
    """Manages PostgreSQL/SQLite database connections, migrations, authentication, and operations."""

    def __init__(self, db_path: Optional[Path] = None, database_url: Optional[str] = None):
        self.db_path = db_path or settings.DB_PATH
        self.schema_path = settings.SCHEMA_PATH
        self.postgres_schema_path = settings.DATABASE_DIR / "postgres_schema.sql"
        self.adapter = DatabaseAdapter(db_path=self.db_path, database_url=database_url)
        self.backend = self.adapter.backend
        self.init_db()
        pose_cnt, rule_cnt, missing_webp = self._get_catalog_counts()
        if not (pose_cnt >= 24 and rule_cnt >= 97 and missing_webp == 0):
            self.seed_initial_poses()
            self.seed_surya_namaskar_poses()
            self.sync_pose_photo_paths()
            self.verify_catalog_integrity()

    @contextmanager
    def get_connection(self):
        """Context manager for PostgreSQL or SQLite database connection."""
        try:
            with self.adapter.connection() as conn:
                yield conn
        except Exception as e:
            logger.error(f"Database error during transaction: {e}")
            raise

    def health_check(self) -> Dict[str, Any]:
        """Returns database connectivity and latency telemetry."""
        return self.adapter.health_check()

    def get_migrations(self) -> List[Dict[str, Any]]:
        """Returns applied migration versions."""
        return get_migration_status(self.adapter)

    def init_db(self) -> None:
        """Initializes tables and runs idempotent migrations across SQLite/PostgreSQL."""
        try:
            if not self.schema_path.exists():
                logger.error(f"Schema file not found at {self.schema_path}")
                return

            run_migrations(
                self.adapter,
                sqlite_schema_path=self.schema_path,
                postgres_schema_path=self.postgres_schema_path,
            )

            # Backward-compatible legacy column checks for SQLite databases
            if self.backend == "sqlite":
                with self.get_connection() as conn:
                    cursor = conn.cursor()
                    cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='users';")
                    if cursor.fetchone():
                        cursor.execute("PRAGMA table_info(users);")
                        columns = [row["name"] for row in cursor.fetchall()]
                        if "google_id" not in columns:
                            cursor.execute("ALTER TABLE users ADD COLUMN google_id TEXT DEFAULT '';")
                        if "auth_provider" not in columns:
                            cursor.execute("ALTER TABLE users ADD COLUMN auth_provider TEXT DEFAULT 'local';")
                        cursor.execute("CREATE INDEX IF NOT EXISTS idx_users_google_id ON users(google_id);")

                    cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='poses';")
                    if cursor.fetchone():
                        cursor.execute("PRAGMA table_info(poses);")
                        p_cols = [row["name"] for row in cursor.fetchall()]
                        if "figure_path" not in p_cols:
                            cursor.execute("ALTER TABLE poses ADD COLUMN figure_path TEXT DEFAULT '';")

            logger.info("Database initialized successfully (%s).", self.backend)
        except Exception as e:
            logger.error(f"Failed to initialize database: {e}")
            raise

    # ==========================================
    # User Authentication & Profile Methods
    # ==========================================

    def seed_default_users(self) -> None:
        """
        Disabled in production-ready builds: never auto-creates hardcoded demo or admin accounts.
        Use `python3 scripts/create_admin.py` to create an authorized administrator explicitly.
        """
        return None

    def get_all_users(self) -> List[Dict[str, Any]]:
        """Retrieves all registered user profiles."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT id, name, email, age, experience, goal, is_admin, role, email_verified, is_suspended, totp_enabled, created_at FROM users ORDER BY id ASC;")
            return [dict(r) for r in cursor.fetchall()]

    def get_pose_by_name(self, name: str) -> Optional[Dict[str, Any]]:
        """Retrieves a yoga pose and its rules by name or Sanskrit name."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT * FROM poses 
                WHERE LOWER(name) = LOWER(?) OR LOWER(sanskrit_name) = LOWER(?);
                """,
                (name.strip(), name.strip()),
            )
            row = cursor.fetchone()
            if not row:
                return None

            pose_dict = dict(row)
            cursor.execute("SELECT joint_name, target_angle, min_angle, max_angle, tolerance, weight, feedback_message FROM pose_rules WHERE pose_id = ?;", (pose_dict["id"],))
            pose_dict["rules"] = [dict(r) for r in cursor.fetchall()]
            for json_col in ("benefits", "instructions", "target_muscles", "common_mistakes"):
                try:
                    pose_dict[json_col] = json.loads(pose_dict[json_col]) if pose_dict.get(json_col) else []
                except Exception:
                    if json_col not in pose_dict or pose_dict[json_col] is None:
                        pose_dict[json_col] = []
            return pose_dict

    def register_user(
        self,
        name: str,
        email: str,
        password: str,
        age: int = 25,
        experience: str = "Beginner",
        goal: str = "General Fitness",
        phone: str = "",
        terms_accepted: bool = True,
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        """
        Registers a new customer profile securely (always non-admin 'customer').
        Enforces strong password requirements and prevents privilege escalation.
        """
        email_clean = (email or "").strip().lower()
        name_clean = (name or "").strip()
        phone_clean = re.sub(r"[^0-9+\-() ]", "", str(phone or "")).strip()[:30]

        if not name_clean:
            return False, "Full Name is required.", None
        if not email_clean or "@" not in email_clean or "." not in email_clean.split("@")[-1]:
            return False, "A valid email address is required.", None
        if not terms_accepted:
            return False, "You must accept the Privacy Policy and Terms of Service.", None
        ok_pw, pw_msg = validate_password_strength(password, min_length=8)
        if not ok_pw:
            return False, pw_msg, None

        pw_hash = hash_password(password)
        terms_ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

        try:
            with self.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT id FROM users WHERE LOWER(email) = ?;", (email_clean,))
                if cursor.fetchone():
                    return False, "An account with this email already exists.", None

                cursor.execute(
                    """
                    INSERT INTO users (name, email, password_hash, age, experience, goal, is_admin, role, phone, terms_accepted_at)
                    VALUES (?, ?, ?, ?, ?, ?, 0, 'customer', ?, ?);
                    """,
                    (name_clean, email_clean, pw_hash, age, experience, goal, phone_clean, terms_ts),
                )
                user_id = cursor.lastrowid
                cursor.execute(
                    "SELECT id, name, email, age, experience, goal, phone, is_admin, role, email_verified, is_suspended, totp_enabled, terms_accepted_at, created_at FROM users WHERE id = ?;",
                    (user_id,),
                )
                row = cursor.fetchone()
                user = dict(row) if row else None
                return True, "Account created successfully.", user

        except Exception as e:
            logger.error(f"Error registering user {email}: {e}")
            return False, "Failed to create account due to database error.", None

    def create_or_promote_admin(
        self,
        name: str,
        email: str,
        password: str,
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        """Controlled CLI helper to provision or promote an administrator securely."""
        email_clean = (email or "").strip().lower()
        name_clean = (name or "").strip() or "Administrator"
        if not email_clean or "@" not in email_clean:
            return False, "A valid email address is required.", None
        ok_pw, pw_msg = validate_password_strength(password, min_length=12)
        if not ok_pw:
            return False, pw_msg, None
        pw_hash = hash_password(password)
        with self.get_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT id FROM users WHERE LOWER(email) = ?;", (email_clean,))
            existing = cur.fetchone()
            if existing:
                uid = int(existing["id"])
                cur.execute(
                    "UPDATE users SET password_hash = ?, is_admin = 1, role = 'admin', email_verified = 1 WHERE id = ?;",
                    (pw_hash, uid),
                )
            else:
                cur.execute(
                    """
                    INSERT INTO users (name, email, password_hash, age, experience, goal, is_admin, role, email_verified)
                    VALUES (?, ?, ?, 25, 'Intermediate', 'General Fitness', 1, 'admin', 1);
                    """,
                    (name_clean, email_clean, pw_hash),
                )
                uid = cur.lastrowid
            cur.execute(
                "SELECT id, name, email, role, is_admin, email_verified FROM users WHERE id = ?;",
                (uid,),
            )
            row = cur.fetchone()
            return True, "Administrator configured.", (dict(row) if row else None)

    def authenticate_user(self, email: str, password: str) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        """
        Authenticates a user via email and password using constant-time verification
        and auto-migrating legacy SHA-256 hashes to Argon2id on successful verification.
        
        Returns:
            Tuple of (success: bool, message: str, user_dict: Optional[dict])
        """
        email_clean = email.strip().lower()

        try:
            with self.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """
                    SELECT id, name, email, password_hash, age, experience, goal, is_admin, role, email_verified, is_suspended, suspended_reason, totp_enabled, totp_secret, created_at
                    FROM users
                    WHERE LOWER(email) = ?;
                    """,
                    (email_clean,),
                )
                row = cursor.fetchone()
                if not row:
                    verify_and_rehash_password(_get_dummy_auth_hash(), password)
                    return False, "Invalid email or password.", None

                if row["is_suspended"]:
                    return False, f"Account is suspended: {row['suspended_reason'] or 'Contact administrator.'}", None

                stored_hash = row["password_hash"]
                is_valid, upgraded_hash = verify_and_rehash_password(stored_hash, password)
                if not is_valid:
                    return False, "Invalid email or password.", None

                # Transparent upgrade of legacy hash to Argon2id
                if upgraded_hash:
                    try:
                        cursor.execute(
                            "UPDATE users SET password_hash = ? WHERE id = ?;",
                            (upgraded_hash, row["id"]),
                        )
                        logger.info(f"User ID {row['id']} credentials upgraded to modern password hash.")
                    except Exception as err:
                        logger.warning(f"Could not upgrade password hash for user {row['id']}: {err}")

                user_dict = dict(row)
                del user_dict["password_hash"]
                user_dict.pop("totp_secret", None)
                return True, f"Welcome back, {user_dict['name']}!", user_dict
        except Exception as e:
            logger.error(f"Authentication error for {email}: {e}")
            return False, "Authentication service error. Please try again.", None

    def get_user_by_id(self, user_id: int) -> Optional[Dict[str, Any]]:
        """Retrieves a user profile by ID."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT id, name, email, age, experience, goal, is_admin, role, email_verified, is_suspended, totp_enabled, avatar_url, google_id, auth_provider, created_at 
                FROM users WHERE id = ?;
                """,
                (user_id,),
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    def get_user_by_email(self, email: str) -> Optional[Dict[str, Any]]:
        """Retrieves a user profile by email."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT id, name, email, age, experience, goal, is_admin, role, email_verified, is_suspended, totp_enabled, avatar_url, google_id, auth_provider, created_at 
                FROM users WHERE LOWER(email) = ?;
                """,
                (email.strip().lower(),),
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    def get_or_create_google_user(
        self,
        email: str,
        name: str,
        google_id: str,
        avatar_url: Optional[str] = None,
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        """
        Authenticates an existing user via Google or provisions a new user profile.
        Preserves existing accounts, admin status, and session history if an account
        with the same email already exists.
        
        Returns:
            Tuple of (success: bool, message: str, user_dict: Optional[dict])
        """
        email_clean = email.strip().lower()
        if not email_clean or not google_id:
            return False, "Invalid Google profile data provided.", None

        with self.get_connection() as conn:
            cursor = conn.cursor()
            # 1. First check if user with matching google_id exists
            cursor.execute(
                """
                SELECT id, name, email, age, experience, goal, is_admin, avatar_url, auth_provider, created_at
                FROM users WHERE google_id = ?;
                """,
                (str(google_id),),
            )
            row = cursor.fetchone()

            # 2. If not found by google_id, check if user exists by email (link existing account)
            if not row:
                cursor.execute(
                    """
                    SELECT id, name, email, age, experience, goal, is_admin, avatar_url, auth_provider, created_at
                    FROM users WHERE LOWER(email) = ?;
                    """,
                    (email_clean,),
                )
                row = cursor.fetchone()
                if row:
                    user_id = row["id"]
                    cursor.execute(
                        """
                        UPDATE users
                        SET google_id = ?,
                            avatar_url = CASE WHEN ? != '' THEN ? ELSE avatar_url END,
                            auth_provider = CASE WHEN auth_provider IS NULL OR auth_provider = 'local' THEN 'google_linked' ELSE auth_provider END
                        WHERE id = ?;
                        """,
                        (str(google_id), avatar_url or "", avatar_url or "", user_id),
                    )
                    cursor.execute(
                        """
                        SELECT id, name, email, age, experience, goal, is_admin, avatar_url, auth_provider, created_at
                        FROM users WHERE id = ?;
                        """,
                        (user_id,),
                    )
                    row = cursor.fetchone()
                    logger.info(f"Existing account '{email_clean}' successfully linked to Google ID {google_id}.")

            # 3. If user exists (by google_id or linked by email), return user
            if row:
                user_dict = dict(row)
                return True, f"Welcome back, {user_dict['name']}!", user_dict

            # 4. Otherwise, register a new user profile
            import secrets
            placeholder_hash = hash_password(secrets.token_urlsafe(32))
            display_name = name.strip() or email_clean.split("@")[0].capitalize()

            cursor.execute(
                """
                INSERT INTO users (name, email, password_hash, age, experience, goal, avatar_url, is_admin, google_id, auth_provider)
                VALUES (?, ?, ?, 25, 'Beginner', 'General Fitness', ?, 0, ?, 'google');
                """,
                (display_name, email_clean, placeholder_hash, avatar_url or "", str(google_id)),
            )
            new_id = cursor.lastrowid
            cursor.execute(
                """
                SELECT id, name, email, age, experience, goal, is_admin, avatar_url, auth_provider, created_at
                FROM users WHERE id = ?;
                """,
                (new_id,),
            )
            new_row = cursor.fetchone()
            new_user = dict(new_row)
            logger.info(f"New user '{email_clean}' registered via Google Sign-In with ID {new_id}.")
            return True, f"Welcome to KI.AI, {new_user['name']}!", new_user

    def update_user_profile(
        self,
        user_id: int,
        name: Optional[str] = None,
        age: Optional[int] = None,
        experience: Optional[str] = None,
        goal: Optional[str] = None,
    ) -> bool:
        """Updates user profile settings."""
        fields = []
        params = []
        if name is not None:
            fields.append("name = ?")
            params.append(name.strip())
        if age is not None:
            fields.append("age = ?")
            params.append(age)
        if experience is not None:
            fields.append("experience = ?")
            params.append(experience)
        if goal is not None:
            fields.append("goal = ?")
            params.append(goal)

        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE users
                SET name = COALESCE(?, name),
                    experience = COALESCE(?, experience),
                    goal = COALESCE(?, goal)
                WHERE id = ?;
                """,
                (name, experience, goal, user_id),
            )
            return cursor.rowcount > 0

    def create_user(
        self,
        name: str,
        arg2: Any = None,
        arg3: Any = None,
        arg4: Any = None,
        email: Optional[str] = None,
        password: Optional[str] = None,
        age: int = 25,
        difficulty: str = "Beginner",
        experience: str = "Beginner",
        goal: str = "General Fitness",
    ) -> int:
        """Helper to create or register a user and return their integer ID (supports all calling conventions)."""
        clean_name = str(name).strip()
        user_email = email
        user_pw = password or secrets.token_urlsafe(18) + "9A"
        user_age = age
        user_exp = difficulty or experience or "Beginner"
        user_goal = goal or "General Fitness"

        # Check if 2nd positional argument is age (int) e.g. create_user("John", 30, "Intermediate", "Strength")
        if isinstance(arg2, int):
            user_age = arg2
            if arg3 is not None:
                user_exp = str(arg3)
            if arg4 is not None:
                user_goal = str(arg4)
            if not user_email:
                user_email = f"{clean_name.lower().replace(' ', '_')}@ki.ai"
        elif isinstance(arg2, str) and "@" in arg2:
            user_email = arg2
            if arg3 is not None:
                user_pw = str(arg3)
            if isinstance(arg4, int):
                user_age = arg4
        elif arg2 is not None:
            user_email = str(arg2)

        if not user_email:
            user_email = f"{clean_name.lower().replace(' ', '_')}@ki.ai"

        success, msg, user = self.register_user(
            name=clean_name,
            email=user_email,
            password=user_pw,
            age=user_age,
            experience=user_exp,
            goal=user_goal,
        )
        if success and user:
            return user["id"]
        
        existing = self.get_user_by_email(user_email)
        return existing["id"] if existing else 1

    def update_user_password(self, user_id: int, new_password: str) -> bool:
        """Updates user's hashed password securely."""
        pw_hash = hash_password(new_password)
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("UPDATE users SET password_hash = ? WHERE id = ?;", (pw_hash, user_id))
            return cursor.rowcount > 0

    def get_user_stats(self, user_id: int) -> Dict[str, Any]:
        """Calculates comprehensive lifetime metrics for a user."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT 
                    COUNT(*) AS total_sessions,
                    COALESCE(AVG(average_score), 0.0) AS avg_score,
                    COALESCE(MAX(final_score), 0.0) AS best_score,
                    COALESCE(SUM(duration), 0) AS total_seconds,
                    COALESCE(SUM(hold_duration), 0) AS total_hold_seconds
                FROM practice_sessions
                WHERE user_id = ?;
                """,
                (user_id,),
            )
            row = cursor.fetchone()

            # Find most practiced pose
            cursor.execute(
                """
                SELECT p.name, COUNT(*) as count
                FROM practice_sessions ps
                JOIN poses p ON ps.pose_id = p.id
                WHERE ps.user_id = ?
                GROUP BY ps.pose_id, p.id, p.name
                ORDER BY count DESC
                LIMIT 1;
                """,
                (user_id,),
            )
            fav_row = cursor.fetchone()
            fav_pose = fav_row["name"] if fav_row else "None yet"

            total_sec = row["total_seconds"] if row else 0
            hold_sec = row["total_hold_seconds"] if row else 0
            avg = round(float(row["avg_score"]), 1) if row else 0.0
            best = round(float(row["best_score"]), 1) if row else 0.0
            sessions_count = row["total_sessions"] if row else 0

            return {
                "total_sessions": sessions_count,
                "completed_sessions": sessions_count,
                "avg_score": avg,
                "overall_avg_score": avg,
                "average_score": avg,
                "best_score": best,
                "total_seconds": total_sec,
                "total_practice_time": total_sec,
                "total_minutes": round(total_sec / 60, 1),
                "total_hold_seconds": hold_sec,
                "total_hold_time": hold_sec,
                "favorite_pose": fav_pose,
                "most_practiced_pose": fav_pose,
            }

    # ==========================================
    # Pose & Rule Seeding & Retrieval
    # ==========================================

    def seed_initial_poses(self) -> None:
        """Seeds predefined yoga poses from data/poses.json if poses table is empty or updates figure_paths."""
        try:
            if not settings.POSES_JSON_PATH.exists():
                logger.warning(f"Poses JSON not found at {settings.POSES_JSON_PATH}")
                return

            with open(settings.POSES_JSON_PATH, "r", encoding="utf-8") as f:
                poses_data = json.load(f)

            with self.get_connection() as conn:
                cursor = conn.cursor()
                for p in poses_data:
                    fig_path = p.get("figure_path") or p.get("pose_figure") or f"assets/pose_figures/{p.get('name', '').lower().replace(' ', '_')}.svg"
                    img_path = p.get("image_path") or f"assets/images/yoga/{p.get('name', '').lower().replace(' ', '_')}.jpg"

                    cursor.execute(
                        """
                        INSERT OR IGNORE INTO poses (
                            id, name, sanskrit_name, category, difficulty, goal,
                            description, benefits, instructions, precautions,
                            image_path, figure_path, target_muscles, breathing_instructions,
                            common_mistakes, contraindications, beginner_modifications,
                            advanced_variations, hold_duration, is_custom
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0);
                        """,
                        (
                            p.get("id"),
                            p.get("name"),
                            p.get("sanskrit_name"),
                            p.get("category"),
                            p.get("difficulty"),
                            p.get("goal"),
                            p.get("description"),
                            json.dumps(p.get("benefits", [])),
                            json.dumps(p.get("instructions", [])),
                            p.get("precautions"),
                            img_path,
                            fig_path,
                            json.dumps(p.get("target_muscles", [])),
                            p.get("breathing_instructions", ""),
                            json.dumps(p.get("common_mistakes", [])),
                            p.get("contraindications", ""),
                            p.get("beginner_modifications", ""),
                            p.get("advanced_variations", ""),
                            p.get("hold_duration", 20),
                        ),
                    )
                    # Update existing poses with enriched educational metadata and figure_path
                    cursor.execute(
                        """
                        UPDATE poses 
                        SET figure_path = ?, image_path = ?,
                            target_muscles = ?, breathing_instructions = ?,
                            common_mistakes = ?, contraindications = ?,
                            beginner_modifications = ?, advanced_variations = ?
                        WHERE id = ? OR LOWER(name) = LOWER(?);
                        """,
                        (
                            fig_path,
                            img_path,
                            json.dumps(p.get("target_muscles", [])),
                            p.get("breathing_instructions", ""),
                            json.dumps(p.get("common_mistakes", [])),
                            p.get("contraindications", ""),
                            p.get("beginner_modifications", ""),
                            p.get("advanced_variations", ""),
                            p.get("id"),
                            p.get("name"),
                        ),
                    )
                    pose_id = p.get("id")

                    # Insert Pose Rules if not present
                    cursor.execute("SELECT COUNT(*) FROM pose_rules WHERE pose_id = ?;", (pose_id,))
                    if cursor.fetchone()[0] == 0:
                        for r in p.get("rules", []):
                            cursor.execute(
                                """
                                INSERT INTO pose_rules (
                                    pose_id, joint_name, target_angle, min_angle, max_angle,
                                    tolerance, weight, feedback_message
                                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                                """,
                                (
                                    pose_id,
                                    r.get("joint_name"),
                                    r.get("target_angle"),
                                    r.get("target_angle") - r.get("tolerance", 15.0),
                                    r.get("target_angle") + r.get("tolerance", 15.0),
                                    r.get("tolerance", 15.0),
                                    r.get("weight", 15.0),
                                    r.get("feedback_message"),
                                ),
                            )
                if self.backend == "postgresql":
                    sync_table_sequence(conn, "poses", "id")
                    sync_table_sequence(conn, "pose_rules", "id")
            logger.info("Initial library poses and figure paths synchronized successfully.")
        except Exception as e:
            logger.exception(f"Failed to seed initial poses: {e}")
            raise

    def seed_surya_namaskar_poses(self) -> None:
        """Seeds Surya Namaskar 12-step sequence idempotently from data/surya_namaskar.json."""
        try:
            if not settings.SURYA_JSON_PATH.exists():
                return

            with open(settings.SURYA_JSON_PATH, "r", encoding="utf-8") as f:
                surya_data = json.load(f)

            with self.get_connection() as conn:
                if self.backend == "postgresql":
                    # Advance poses_id_seq past explicit core pose IDs (1..12) before inserting
                    sync_table_sequence(conn, "poses", "id")

                cursor = conn.cursor()
                for step in surya_data:
                    step_num = step.get("step_number", 1)
                    pose_name = f"Step {step_num}: {step.get('name')}"
                    fig_path = step.get("figure_path") or f"assets/pose_figures/surya_{step_num}.svg"
                    img_path = f"assets/images/yoga/surya_{step_num}.png"

                    cursor.execute("SELECT id FROM poses WHERE LOWER(name) = LOWER(?);", (pose_name,))
                    existing = cursor.fetchone()
                    if existing:
                        pose_id = existing["id"] if isinstance(existing, dict) else existing[0]
                        cursor.execute(
                            """
                            UPDATE poses SET figure_path = ?, target_muscles = ?, breathing_instructions = ?,
                                common_mistakes = ?, contraindications = ?, beginner_modifications = ?, advanced_variations = ?
                            WHERE id = ?;
                            """,
                            (
                                fig_path,
                                json.dumps(step.get("target_muscles", [])),
                                step.get("breathing_instructions", ""),
                                json.dumps(step.get("common_mistakes", [])),
                                step.get("contraindications", ""),
                                step.get("beginner_modifications", ""),
                                step.get("advanced_variations", ""),
                                pose_id,
                            ),
                        )
                    else:
                        cursor.execute(
                            """
                            INSERT OR IGNORE INTO poses (
                                name, sanskrit_name, category, difficulty, goal,
                                description, benefits, instructions, precautions,
                                image_path, figure_path, target_muscles, breathing_instructions,
                                common_mistakes, contraindications, beginner_modifications,
                                advanced_variations, hold_duration, is_custom
                            ) VALUES (?, ?, 'Surya Namaskar', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0);
                            """,
                            (
                                pose_name,
                                step.get("sanskrit_name"),
                                step.get("difficulty", "Beginner"),
                                step.get("target_goal", "Flexibility"),
                                step.get("description"),
                                json.dumps([step.get("benefits", "")]),
                                step.get("instructions"),
                                step.get("precautions"),
                                img_path,
                                fig_path,
                                json.dumps(step.get("target_muscles", [])),
                                step.get("breathing_instructions", ""),
                                json.dumps(step.get("common_mistakes", [])),
                                step.get("contraindications", ""),
                                step.get("beginner_modifications", ""),
                                step.get("advanced_variations", ""),
                                step.get("hold_duration", 10),
                            ),
                        )
                        cursor.execute("SELECT id FROM poses WHERE LOWER(name) = LOWER(?);", (pose_name,))
                        inserted = cursor.fetchone()
                        if not inserted:
                            raise RuntimeError(f"Failed to resolve Surya pose ID for {pose_name}")
                        pose_id = inserted["id"] if isinstance(inserted, dict) else inserted[0]

                    cursor.execute("SELECT COUNT(*) FROM pose_rules WHERE pose_id = ?;", (pose_id,))
                    rule_cnt_row = cursor.fetchone()
                    rule_cnt = (rule_cnt_row[0] if not isinstance(rule_cnt_row, dict) else next(iter(rule_cnt_row.values())))
                    if rule_cnt == 0:
                        for r in step.get("rules", []):
                            cursor.execute(
                                """
                                INSERT INTO pose_rules (
                                    pose_id, joint_name, target_angle, min_angle, max_angle,
                                    tolerance, weight, feedback_message
                                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                                """,
                                (
                                    pose_id,
                                    r.get("joint_name"),
                                    r.get("target_angle"),
                                    r.get("target_angle") - r.get("tolerance", 15.0),
                                    r.get("target_angle") + r.get("tolerance", 15.0),
                                    r.get("tolerance", 15.0),
                                    r.get("weight", 20.0),
                                    r.get("feedback_message"),
                                ),
                            )

                if self.backend == "postgresql":
                    sync_table_sequence(conn, "poses", "id")
                    sync_table_sequence(conn, "pose_rules", "id")
            logger.info("Surya Namaskar poses seeded successfully.")
        except Exception as e:
            logger.exception(f"Failed to seed Surya Namaskar poses: {e}")
            raise

    def sync_pose_photo_paths(self) -> None:
        """Populates verified WebP reference photo paths from pose_asset_manifest.json idempotently."""
        try:
            manifest_path = settings.BASE_DIR / "data" / "pose_asset_manifest.json"
            if not manifest_path.exists():
                return
            with open(manifest_path, "r", encoding="utf-8") as f:
                manifest = json.load(f)
            assets = manifest.get("assets", [])
            if not assets:
                return
            with self.get_connection() as conn:
                cursor = conn.cursor()
                for entry in assets:
                    pose_id = entry.get("pose_id")
                    name = entry.get("name")
                    webp_path = entry.get("required_filename_webp")
                    if not webp_path:
                        continue
                    cursor.execute(
                        """
                        UPDATE poses
                        SET photo_webp_path = ?
                        WHERE (LOWER(name) = LOWER(?) OR (id = ? AND is_custom = 0))
                          AND (photo_webp_path IS NULL OR photo_webp_path = '');
                        """,
                        (webp_path, name, pose_id),
                    )
        except Exception as e:
            logger.exception(f"Failed to sync pose WebP paths from manifest: {e}")
            raise

    def _get_catalog_counts(self) -> Tuple[int, int, int]:
        """Returns (builtin_pose_count, builtin_rule_count, missing_webp_count) in one query."""
        with self.get_connection() as conn:
            cur = conn.cursor()
            row = cur.execute(
                """
                SELECT
                    (SELECT COUNT(*) FROM poses WHERE is_custom = 0) AS pose_cnt,
                    (SELECT COUNT(*) FROM pose_rules pr JOIN poses p ON pr.pose_id = p.id WHERE p.is_custom = 0) AS rule_cnt,
                    (SELECT COUNT(*) FROM poses WHERE is_custom = 0 AND (photo_webp_path IS NULL OR photo_webp_path = '')) AS missing_webp;
                """
            ).fetchone()
            if isinstance(row, dict):
                return int(row["pose_cnt"]), int(row["rule_cnt"]), int(row["missing_webp"])
            return int(row[0]), int(row[1]), int(row[2])

    def _is_catalog_complete(self) -> bool:
        """True when all 24 builtin poses, 97 rules, and WebP paths are already present."""
        if not (settings.POSES_JSON_PATH.exists() and settings.SURYA_JSON_PATH.exists()):
            return True
        pose_cnt, rule_cnt, missing_webp = self._get_catalog_counts()
        return pose_cnt >= 24 and rule_cnt >= 97 and missing_webp == 0

    def verify_catalog_integrity(self) -> None:
        """Verifies core + Surya Namaskar poses, rules, and WebP mappings are complete on startup."""
        pose_cnt, rule_cnt, missing_webp = self._get_catalog_counts()

        if settings.POSES_JSON_PATH.exists() and settings.SURYA_JSON_PATH.exists():
            if pose_cnt < 24 or rule_cnt < 97 or missing_webp > 0:
                msg = (
                    f"Incomplete yoga catalog detected after seeding: poses={pose_cnt}/24, "
                    f"pose_rules={rule_cnt}/97, missing_webp={missing_webp}"
                )
                logger.error(msg)
                if settings.IS_PRODUCTION or settings.REQUIRE_POSTGRES:
                    raise RuntimeError(msg)

    def get_all_poses(self) -> List[Dict[str, Any]]:
        """Retrieves all yoga poses with attached rules and figure paths."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT *
                FROM poses
                ORDER BY is_custom ASC, category ASC, id ASC;
                """
            )
            rows = cursor.fetchall()
            poses: List[Dict[str, Any]] = []

            # Pre-fetch all rules
            cursor.execute("SELECT pose_id, joint_name, target_angle, min_angle, max_angle, tolerance, weight, feedback_message FROM pose_rules;")
            all_rules = cursor.fetchall()
            rules_by_pose: Dict[int, List[Dict[str, Any]]] = {}
            for r in all_rules:
                p_id = r["pose_id"]
                if p_id not in rules_by_pose:
                    rules_by_pose[p_id] = []
                rules_by_pose[p_id].append(dict(r))

            for r in rows:
                p_dict = dict(r)
                p_dict["rules"] = rules_by_pose.get(p_dict["id"], [])
                for json_col in ("benefits", "instructions", "target_muscles", "common_mistakes"):
                    try:
                        p_dict[json_col] = json.loads(p_dict[json_col]) if p_dict.get(json_col) else []
                    except Exception:
                        if json_col not in p_dict or p_dict[json_col] is None:
                            p_dict[json_col] = []

                # Guarantee figure_path exists
                if not p_dict.get("figure_path"):
                    slug = p_dict.get("name", "").lower().replace(" ", "_").replace("step_", "surya_")
                    p_dict["figure_path"] = f"assets/pose_figures/{slug}.svg"

                poses.append(p_dict)
            return poses

    def get_surya_namaskar_poses(self) -> List[Dict[str, Any]]:
        """Retrieves the 12 sequential Surya Namaskar poses."""
        all_poses = self.get_all_poses()
        surya = [p for p in all_poses if p.get("category") == "Surya Namaskar"]
        surya.sort(key=lambda x: x.get("id", 0))
        return surya

    def get_pose_by_id(self, pose_id: int) -> Optional[Dict[str, Any]]:
        """Retrieves a single yoga pose and its rules by ID."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM poses WHERE id = ?;", (pose_id,))
            row = cursor.fetchone()
            if not row:
                return None

            pose_dict = dict(row)
            cursor.execute("SELECT joint_name, target_angle, min_angle, max_angle, tolerance, weight, feedback_message FROM pose_rules WHERE pose_id = ?;", (pose_id,))
            pose_dict["rules"] = [dict(r) for r in cursor.fetchall()]
            for json_col in ("benefits", "instructions", "target_muscles", "common_mistakes"):
                try:
                    pose_dict[json_col] = json.loads(pose_dict[json_col]) if pose_dict.get(json_col) else []
                except Exception:
                    if json_col not in pose_dict or pose_dict[json_col] is None:
                        pose_dict[json_col] = []

            if not pose_dict.get("figure_path"):
                slug = pose_dict.get("name", "").lower().replace(" ", "_").replace("step_", "surya_")
                pose_dict["figure_path"] = f"assets/pose_figures/{slug}.svg"

            return pose_dict

    def add_custom_pose(
        self,
        name: str,
        category: str,
        difficulty: str,
        goal: str,
        description: str,
        rules: List[Dict[str, Any]],
        user_id: Optional[int] = None,
        created_by: Optional[int] = None,
        hold_duration: int = 20,
        benefits: Optional[List[str]] = None,
        instructions: Optional[List[str]] = None,
        precautions: str = "",
        image_path: Optional[str] = None,
        reference_data: Optional[Dict[str, Any]] = None,
    ) -> int:
        """Saves a user-created custom yoga pose and its rules."""
        author_id = user_id if user_id is not None else created_by

        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO poses (
                    name, sanskrit_name, category, difficulty, goal,
                    description, benefits, instructions, precautions, image_path,
                    hold_duration, is_custom, created_by
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?);
                """,
                (
                    name.strip(),
                    name.strip(),
                    category,
                    difficulty,
                    goal,
                    description,
                    json.dumps(benefits or []),
                    json.dumps(instructions or []),
                    precautions,
                    image_path,
                    hold_duration,
                    author_id,
                ),
            )
            pose_id = cursor.lastrowid

            for r in rules:
                cursor.execute(
                    """
                    INSERT INTO pose_rules (
                        pose_id, joint_name, target_angle, min_angle, max_angle,
                        tolerance, weight, feedback_message
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        pose_id,
                        r.get("joint_name"),
                        r.get("target_angle"),
                        r.get("min_angle", r.get("target_angle") - r.get("tolerance", 15.0)),
                        r.get("max_angle", r.get("target_angle") + r.get("tolerance", 15.0)),
                        r.get("tolerance", settings.DEFAULT_TOLERANCE_DEGREES),
                        r.get("weight", 15.0),
                        r.get("feedback_message", f"Adjust your {r.get('joint_name', '').replace('_', ' ')}"),
                    ),
                )

            if reference_data:
                cursor.execute(
                    """
                    INSERT INTO custom_pose_templates (pose_id, reference_data)
                    VALUES (?, ?);
                    """,
                    (pose_id, json.dumps(reference_data)),
                )

            logger.info(f"Custom pose '{name}' created successfully with ID: {pose_id}")
            return pose_id

    def get_custom_template(self, pose_id: int) -> Optional[Dict[str, Any]]:
        """Retrieves stored custom template reference data."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT reference_data FROM custom_pose_templates WHERE pose_id = ?;", (pose_id,))
            row = cursor.fetchone()
            if row and row["reference_data"]:
                try:
                    return json.loads(row["reference_data"])
                except Exception:
                    return {}
            return None

    def get_user_sessions(self, user_id: int, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        """Retrieves sessions recorded for a user with optional limit."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            query = """
                SELECT ps.id, ps.pose_id, p.name AS pose_name, p.category, p.difficulty,
                       ps.duration, ps.average_score, ps.final_score, ps.hold_duration,
                       ps.corrections_count, ps.created_at
                FROM practice_sessions ps
                JOIN poses p ON ps.pose_id = p.id
                WHERE ps.user_id = ?
                ORDER BY ps.created_at DESC
            """
            params = [user_id]
            if limit is not None and limit > 0:
                query += " LIMIT ?"
                params.append(limit)
            query += ";"
            cursor.execute(query, tuple(params))
            return [dict(r) for r in cursor.fetchall()]

    # ==========================================
    # Practice Session & History CRUD
    # ==========================================

    def save_practice_session(
        self,
        user_id: int,
        pose_id: int,
        duration: int,
        average_score: float,
        final_score: float,
        hold_duration: int = 0,
        corrections_count: int = 0,
        feedback_items: Optional[List[Dict[str, Any]]] = None,
    ) -> int:
        """Records completed practice session and optional feedback logs."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO practice_sessions (
                    user_id, pose_id, duration, average_score, final_score,
                    hold_duration, corrections_count
                ) VALUES (?, ?, ?, ?, ?, ?, ?);
                """,
                (user_id, pose_id, duration, average_score, final_score, hold_duration, corrections_count),
            )
            session_id = cursor.lastrowid

            if feedback_items:
                for fb in feedback_items:
                    cursor.execute(
                        """
                        INSERT INTO feedback (session_id, body_part, message, accuracy)
                        VALUES (?, ?, ?, ?);
                        """,
                        (session_id, fb.get("body_part", "general"), fb.get("message", ""), float(fb.get("accuracy", average_score))),
                    )

            today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            self._upsert_daily_activity_conn(
                conn,
                user_id=user_id,
                activity_date=today,
                add_minutes=max(0.1, round(duration / 60.0, 2)),
                accuracy=float(average_score),
                increment_session=True,
            )

            logger.info(f"Practice session recorded. ID: {session_id}, Avg Score: {average_score:.1f}%")
            return session_id

    def get_recent_sessions(self, user_id: int, limit: int = 5) -> List[Dict[str, Any]]:
        """Retrieves recent workout history with pose names."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT ps.id, ps.pose_id, p.name AS pose_name, p.category, p.difficulty,
                       ps.duration, ps.average_score, ps.final_score, ps.hold_duration,
                       ps.corrections_count, ps.created_at
                FROM practice_sessions ps
                JOIN poses p ON ps.pose_id = p.id
                WHERE ps.user_id = ?
                ORDER BY ps.created_at DESC
                LIMIT ?;
                """,
                (user_id, limit),
            )
            return [dict(r) for r in cursor.fetchall()]

    def get_all_practice_history(
        self,
        user_id: int,
        pose_filter: Optional[str] = None,
        min_score: Optional[float] = None,
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        """Retrieves filterable practice history."""
        query = """
            SELECT ps.id, ps.pose_id, p.name AS pose_name, p.category, p.difficulty,
                   ps.duration, ps.average_score, ps.final_score, ps.hold_duration,
                   ps.corrections_count, ps.created_at
            FROM practice_sessions ps
            JOIN poses p ON ps.pose_id = p.id
            WHERE ps.user_id = ?
        """
        params: List[Any] = [user_id]

        if pose_filter and pose_filter != "All":
            query += " AND p.name LIKE ?"
            params.append(f"%{pose_filter}%")
        if min_score is not None and min_score > 0:
            query += " AND ps.average_score >= ?"
            params.append(min_score)

        query += " ORDER BY ps.created_at DESC LIMIT ?;"
        params.append(limit)

        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(query, tuple(params))
            return [dict(r) for r in cursor.fetchall()]

    def get_analytics_score_progression(self, user_id: int) -> List[Dict[str, Any]]:
        """Retrieves chronological score samples for progress charts."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT ps.id, ps.average_score, ps.final_score, ps.created_at, p.name AS pose_name
                FROM practice_sessions ps
                JOIN poses p ON ps.pose_id = p.id
                WHERE ps.user_id = ?
                ORDER BY ps.created_at ASC;
                """,
                (user_id,),
            )
            return [dict(r) for r in cursor.fetchall()]

    def get_score_history_timeline(self, user_id: int, limit: int = 15) -> List[Dict[str, Any]]:
        """Retrieves chronological score timeline for progress window charts."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT ps.id, ps.average_score, ps.final_score, ps.created_at, p.name AS pose_name
                FROM practice_sessions ps
                JOIN poses p ON ps.pose_id = p.id
                WHERE ps.user_id = ?
                ORDER BY ps.created_at ASC
                LIMIT ?;
                """,
                (user_id, limit),
            )
            return [dict(r) for r in cursor.fetchall()]

    def get_pose_performance_breakdown(self, user_id: int) -> List[Dict[str, Any]]:
        """Returns average accuracy grouped by pose for comparative bar charts."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT p.name AS pose_name, 
                       AVG(ps.average_score) AS avg_score,
                       COUNT(ps.id) AS session_count,
                       MAX(ps.average_score) AS best_score
                FROM practice_sessions ps
                JOIN poses p ON ps.pose_id = p.id
                WHERE ps.user_id = ?
                GROUP BY ps.pose_id, p.id, p.name
                ORDER BY avg_score DESC;
                """,
                (user_id,),
            )
            return [dict(r) for r in cursor.fetchall()]

    # ==========================================
    # User Preferences & Onboarding Methods
    # ==========================================

    def get_user_preferences(self, user_id: int) -> Dict[str, Any]:
        """Retrieves user onboarding preferences or returns smart defaults."""
        user = self.get_user_by_id(user_id) or {}
        default_pref = {
            "user_id": user_id,
            "goal": user.get("goal", "General Fitness"),
            "level": user.get("experience", "Beginner"),
            "duration_minutes": 20,
            "focus_area": "Full Body",
            "voice_enabled": 1,
            "voice_speed": 1.0,
            "onboarding_completed": 1 if user else 0,
        }
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT user_id, goal, level, duration_minutes, focus_area, voice_enabled, voice_speed, onboarding_completed, updated_at
                FROM user_preferences
                WHERE user_id = ?;
                """,
                (user_id,),
            )
            row = cursor.fetchone()
            if row:
                return dict(row)
            if not user:
                return default_pref
            # Seed default preferences row for valid existing users
            cursor.execute(
                """
                INSERT INTO user_preferences (user_id, goal, level, duration_minutes, focus_area, voice_enabled, voice_speed, onboarding_completed)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    goal = excluded.goal,
                    level = excluded.level,
                    duration_minutes = excluded.duration_minutes,
                    focus_area = excluded.focus_area,
                    voice_enabled = excluded.voice_enabled,
                    voice_speed = excluded.voice_speed,
                    onboarding_completed = excluded.onboarding_completed;
                """,
                (
                    user_id,
                    default_pref["goal"],
                    default_pref["level"],
                    default_pref["duration_minutes"],
                    default_pref["focus_area"],
                    default_pref["voice_enabled"],
                    default_pref["voice_speed"],
                    default_pref["onboarding_completed"],
                ),
            )
            return default_pref

    def save_user_preferences(
        self,
        user_id: int,
        goal: Optional[str] = None,
        level: Optional[str] = None,
        duration_minutes: Optional[int] = None,
        focus_area: Optional[str] = None,
        voice_enabled: Optional[int] = None,
        voice_speed: Optional[float] = None,
        onboarding_completed: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Saves or updates user practice preferences."""
        current = self.get_user_preferences(user_id)
        new_goal = goal if goal is not None else current["goal"]
        new_level = level if level is not None else current["level"]
        new_dur = int(duration_minutes) if duration_minutes is not None else current["duration_minutes"]
        new_focus = focus_area if focus_area is not None else current["focus_area"]
        new_voice = int(voice_enabled) if voice_enabled is not None else current["voice_enabled"]
        new_speed = float(voice_speed) if voice_speed is not None else current["voice_speed"]
        new_onboard = int(onboarding_completed) if onboarding_completed is not None else current["onboarding_completed"]

        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO user_preferences (user_id, goal, level, duration_minutes, focus_area, voice_enabled, voice_speed, onboarding_completed, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(user_id) DO UPDATE SET
                    goal = excluded.goal,
                    level = excluded.level,
                    duration_minutes = excluded.duration_minutes,
                    focus_area = excluded.focus_area,
                    voice_enabled = excluded.voice_enabled,
                    voice_speed = excluded.voice_speed,
                    onboarding_completed = excluded.onboarding_completed,
                    updated_at = CURRENT_TIMESTAMP;
                """,
                (user_id, new_goal, new_level, new_dur, new_focus, new_voice, new_speed, new_onboard),
            )
            # Also sync experience & goal into users table
            cursor.execute(
                """
                UPDATE users SET goal = ?, experience = ? WHERE id = ?;
                """,
                (new_goal, new_level, user_id),
            )
        return self.get_user_preferences(user_id)

    set_user_preferences = save_user_preferences

    # ==========================================
    # Guided Session Plans & Execution Logs
    # ==========================================

    def save_session_plan(self, plan: Dict[str, Any]) -> str:
        """Stores a generated SessionPlan in SQLite."""
        plan_id = plan.get("id") or f"plan_{plan.get('user_id', 1)}_{int(datetime.now().timestamp())}"
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO session_plans (id, user_id, level, goal, duration_minutes, focus, plan_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    level = excluded.level,
                    goal = excluded.goal,
                    duration_minutes = excluded.duration_minutes,
                    focus = excluded.focus,
                    plan_json = excluded.plan_json;
                """,
                (
                    plan_id,
                    plan.get("user_id", 1),
                    plan.get("level", "Beginner"),
                    plan.get("goal", "General Fitness"),
                    int(plan.get("target_duration_minutes", 20)),
                    plan.get("focus_area", "Full Body"),
                    json.dumps(plan),
                ),
            )
            return plan_id

    def get_session_plan(self, plan_id: str) -> Optional[Dict[str, Any]]:
        """Retrieves stored SessionPlan."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT plan_json FROM session_plans WHERE id = ?;", (plan_id,))
            row = cursor.fetchone()
            if row and row["plan_json"]:
                return json.loads(row["plan_json"])
            return None

    def save_guided_session_log(
        self,
        user_id: int,
        session_plan_id: str,
        level: str,
        duration_seconds: int,
        avg_accuracy: float,
        completed_poses: int,
        total_poses: int,
        best_pose: str = "",
        weakest_joint: str = "",
        status: str = "completed",
    ) -> int:
        """Records completed multi-exercise guided AI yoga practice log."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO guided_session_logs (
                    user_id, session_plan_id, level, duration_seconds, avg_accuracy,
                    completed_poses, total_poses, best_pose, weakest_joint, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    user_id,
                    session_plan_id,
                    level,
                    duration_seconds,
                    round(avg_accuracy, 1),
                    completed_poses,
                    total_poses,
                    best_pose,
                    weakest_joint,
                    status,
                ),
            )
            log_id = cursor.lastrowid
            logger.info(f"Guided session log saved. ID: {log_id}, Accuracy: {avg_accuracy:.1f}%")
            return log_id

    def get_guided_session_logs(self, user_id: int, limit: int = 10) -> List[Dict[str, Any]]:
        """Retrieves past guided multi-exercise sessions."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT id, session_plan_id, level, duration_seconds, avg_accuracy,
                       completed_poses, total_poses, best_pose, weakest_joint, status, created_at
                FROM guided_session_logs
                WHERE user_id = ?
                ORDER BY created_at DESC
                LIMIT ?;
                """,
                (user_id, limit),
            )
            return [dict(r) for r in cursor.fetchall()]

    # ==========================================
    # Coach Interaction Log Methods
    # ==========================================

    def save_coach_conversation(
        self,
        user_id: int,
        role: str,
        message: str,
        intent: Optional[str] = None,
        context: Optional[Dict[str, Any]] = None,
    ) -> int:
        """Stores dialogue message with AI Coach."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO coach_conversations (user_id, role, message, intent, context_json)
                VALUES (?, ?, ?, ?, ?);
                """,
                (user_id, role, message, intent or "general", json.dumps(context or {})),
            )
            return cursor.lastrowid

    def get_recent_coach_conversations(self, user_id: int, limit: int = 20) -> List[Dict[str, Any]]:
        """Returns recent chat conversation history with AI Coach."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT id, role, message, intent, created_at
                FROM coach_conversations
                WHERE user_id = ?
                ORDER BY created_at ASC
                LIMIT ?;
                """,
                (user_id, limit),
            )
            return [dict(r) for r in cursor.fetchall()]

    # ==========================================
    # Subscription & Payment Methods
    # ==========================================

    def create_subscription(
        self,
        user_id: int,
        plan: str = "PRO",
        status: str = "ACTIVE",
        provider: str = "razorpay",
        provider_customer_id: Optional[str] = None,
        provider_subscription_id: Optional[str] = None,
        duration_days: int = 30,
    ) -> int:
        """Creates or renews a subscription for user."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            # Deactivate any previous active subscriptions for this user
            cursor.execute(
                """
                UPDATE subscriptions 
                SET status = 'EXPIRED', updated_at = CURRENT_TIMESTAMP
                WHERE user_id = ? AND status IN ('ACTIVE', 'TRIAL');
                """,
                (user_id,)
            )

            end_dt = (datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(days=int(duration_days))).strftime("%Y-%m-%d %H:%M:%S")
            cursor.execute(
                """
                INSERT INTO subscriptions (
                    user_id, plan, status, provider, 
                    provider_customer_id, provider_subscription_id, 
                    start_date, end_date
                )
                VALUES (?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, ?);
                """,
                (user_id, plan, status, provider, provider_customer_id, provider_subscription_id, end_dt)
            )
            return cursor.lastrowid

    def get_active_subscription(self, user_id: int) -> Optional[Dict[str, Any]]:
        """Returns currently active subscription for user, if any."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT id, user_id, plan, status, provider, 
                       provider_customer_id, provider_subscription_id,
                       start_date, end_date, created_at, updated_at
                FROM subscriptions
                WHERE user_id = ? 
                  AND status IN ('ACTIVE', 'TRIAL')
                  AND (end_date IS NULL OR end_date > CURRENT_TIMESTAMP)
                ORDER BY id DESC
                LIMIT 1;
                """,
                (user_id,)
            )
            row = cursor.fetchone()
            if row:
                return dict(row)
            
            # Default fallback to FREE plan record
            return {
                "id": None,
                "user_id": user_id,
                "plan": "FREE",
                "status": "FREE",
                "provider": "razorpay",
                "start_date": None,
                "end_date": None,
            }

    def update_subscription_status(self, subscription_id: int, status: str) -> bool:
        """Updates subscription state (e.g. CANCELLED, EXPIRED, PAST_DUE)."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE subscriptions
                SET status = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?;
                """,
                (status, subscription_id)
            )
            return cursor.rowcount > 0

    def cancel_subscription(self, subscription_id: int) -> bool:
        """Marks subscription as CANCELLED while allowing access until end_date."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE subscriptions
                SET status = 'CANCELLED', updated_at = CURRENT_TIMESTAMP
                WHERE id = ?;
                """,
                (subscription_id,)
            )
            return cursor.rowcount > 0

    def is_user_pro(self, user_id: int) -> bool:
        """Checks whether the user has an active Pro subscription record in the database."""
        sub = self.get_active_subscription(user_id)
        return bool(sub and sub.get("id") and sub.get("plan") == "PRO" and sub.get("status") in ("ACTIVE", "TRIAL"))

    def get_user_entitlements(self, user_id: int) -> Dict[str, Any]:
        """Returns full authoritative entitlement profile for user."""
        from payment.entitlements import EntitlementService
        return EntitlementService.get_user_entitlements(self, user_id)

    def create_payment(
        self,
        user_id: int,
        order_id: str,
        amount: int,
        currency: str = "INR",
        subscription_id: Optional[int] = None,
        provider: str = "razorpay",
    ) -> int:
        """Creates a pending payment record."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO payments (user_id, subscription_id, provider, order_id, amount, currency, status)
                VALUES (?, ?, ?, ?, ?, ?, 'created');
                """,
                (user_id, subscription_id, provider, order_id, amount, currency)
            )
            return cursor.lastrowid

    def update_payment_status(
        self,
        order_id: str,
        status: str,
        payment_id: Optional[str] = None,
        signature: Optional[str] = None,
    ) -> bool:
        """Updates payment record status upon gateway verification."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE payments
                SET status = ?, payment_id = COALESCE(?, payment_id), signature = COALESCE(?, signature)
                WHERE order_id = ?;
                """,
                (status, payment_id, signature, order_id)
            )
            return cursor.rowcount > 0

    def get_payment_by_order_id(self, order_id: str) -> Optional[Dict[str, Any]]:
        """Retrieves a payment record by its order ID."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT id, user_id, subscription_id, provider, order_id, payment_id, amount, currency, status, signature, created_at
                FROM payments
                WHERE order_id = ?
                LIMIT 1;
                """,
                (order_id,)
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    def get_user_payments(self, user_id: int, limit: int = 10) -> List[Dict[str, Any]]:
        """Lists payment history for a user."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT id, order_id, payment_id, amount, currency, status, created_at
                FROM payments
                WHERE user_id = ?
                ORDER BY created_at DESC
                LIMIT ?;
                """,
                (user_id, limit)
            )
            return [dict(r) for r in cursor.fetchall()]

