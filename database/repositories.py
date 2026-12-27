"""
Domain Repository Mixins for KI.AI Production Database.
Provides modular, parameterized queries for:
- Auth sessions, security tokens, 2FA & consent records
- Yoga teacher marketplace, verification & availability
- Private customer-teacher messaging, shared reports & appointments
- AI multi-turn conversations & consented customer memory
- Performance analytics, daily activity rollups, goals & custom routines
- Security events, audit logs & API monitoring
"""

from datetime import datetime, timedelta, timezone
import json
import logging
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)


class ProductionRepositoriesMixin:
    """Mixin extending Database with production domain repositories."""

    # ==========================================
    # Auth Sessions, Tokens & 2FA
    # ==========================================

    def create_auth_session(
        self,
        session_id: str,
        user_id: int,
        device_name: str = "Web Browser",
        user_agent: str = "",
        ip_hash: str = "",
        remember_me: bool = False,
        ttl_hours: int = 24,
    ) -> Dict[str, Any]:
        expires_at = (
            datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(days=30 if remember_me else 0, hours=0 if remember_me else ttl_hours)
        ).strftime("%Y-%m-%d %H:%M:%S")
        with self.get_connection() as conn:
            conn.execute(
                """
                INSERT INTO auth_sessions (
                    id, user_id, device_name, user_agent, ip_hash,
                    remember_me, is_revoked, expires_at, last_active_at
                ) VALUES (?, ?, ?, ?, ?, ?, 0, ?, CURRENT_TIMESTAMP);
                """,
                (
                    session_id,
                    int(user_id),
                    device_name[:120],
                    (user_agent or "")[:250],
                    ip_hash[:64],
                    1 if remember_me else 0,
                    expires_at,
                ),
            )
            conn.execute("UPDATE users SET last_login_at = CURRENT_TIMESTAMP WHERE id = ?;", (int(user_id),))
        return {"id": session_id, "user_id": user_id, "expires_at": expires_at, "remember_me": remember_me}

    def get_auth_session(self, session_id: str) -> Optional[Dict[str, Any]]:
        if not session_id:
            return None
        with self.get_connection() as conn:
            row = conn.execute(
                """
                SELECT * FROM auth_sessions
                WHERE id = ? AND is_revoked = 0 AND expires_at > CURRENT_TIMESTAMP;
                """,
                (session_id,),
            ).fetchone()
            return dict(row) if row else None

    def touch_auth_session(self, session_id: str) -> None:
        if not session_id:
            return
        with self.get_connection() as conn:
            conn.execute(
                "UPDATE auth_sessions SET last_active_at = CURRENT_TIMESTAMP WHERE id = ?;",
                (session_id,),
            )

    def list_user_auth_sessions(self, user_id: int) -> List[Dict[str, Any]]:
        with self.get_connection() as conn:
            rows = conn.execute(
                """
                SELECT id, device_name, user_agent, remember_me, is_revoked, expires_at, last_active_at, created_at
                FROM auth_sessions
                WHERE user_id = ? AND is_revoked = 0 AND expires_at > CURRENT_TIMESTAMP
                ORDER BY last_active_at DESC;
                """,
                (int(user_id),),
            ).fetchall()
            return [dict(r) for r in rows]

    def revoke_auth_session(self, session_id: str, user_id: Optional[int] = None) -> bool:
        with self.get_connection() as conn:
            if user_id is not None:
                cur = conn.execute(
                    "UPDATE auth_sessions SET is_revoked = 1 WHERE id = ? AND user_id = ?;",
                    (session_id, int(user_id)),
                )
            else:
                cur = conn.execute("UPDATE auth_sessions SET is_revoked = 1 WHERE id = ?;", (session_id,))
            return cur.rowcount > 0

    def revoke_all_user_sessions(self, user_id: int, except_session_id: Optional[str] = None) -> int:
        with self.get_connection() as conn:
            if except_session_id:
                cur = conn.execute(
                    "UPDATE auth_sessions SET is_revoked = 1 WHERE user_id = ? AND id != ?;",
                    (int(user_id), except_session_id),
                )
            else:
                cur = conn.execute(
                    "UPDATE auth_sessions SET is_revoked = 1 WHERE user_id = ?;",
                    (int(user_id),),
                )
            return cur.rowcount

    def create_auth_token(self, user_id: int, token_hash: str, token_type: str, ttl_minutes: int = 30) -> int:
        expires_at = (datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(minutes=ttl_minutes)).strftime("%Y-%m-%d %H:%M:%S")
        with self.get_connection() as conn:
            cur = conn.execute(
                """
                INSERT INTO auth_tokens (user_id, token_hash, token_type, expires_at)
                VALUES (?, ?, ?, ?);
                """,
                (int(user_id), token_hash, token_type, expires_at),
            )
            return cur.lastrowid or 0

    def consume_auth_token(self, token_hash: str, token_type: str) -> Optional[int]:
        with self.get_connection() as conn:
            row = conn.execute(
                """
                SELECT id, user_id FROM auth_tokens
                WHERE token_hash = ? AND token_type = ? AND used_at IS NULL AND expires_at > CURRENT_TIMESTAMP;
                """,
                (token_hash, token_type),
            ).fetchone()
            if not row:
                return None
            conn.execute("UPDATE auth_tokens SET used_at = CURRENT_TIMESTAMP WHERE id = ?;", (row["id"],))
            return int(row["user_id"])

    def set_user_email_verified(self, user_id: int, verified: bool = True) -> bool:
        with self.get_connection() as conn:
            cur = conn.execute(
                "UPDATE users SET email_verified = ? WHERE id = ?;",
                (1 if verified else 0, int(user_id)),
            )
            return cur.rowcount > 0

    def configure_user_totp(
        self,
        user_id: int,
        secret: Optional[str],
        enabled: bool,
        backup_codes: Optional[List[str]] = None,
    ) -> bool:
        with self.get_connection() as conn:
            cur = conn.execute(
                """
                UPDATE users
                SET totp_secret = ?, totp_enabled = ?, backup_codes_json = ?
                WHERE id = ?;
                """,
                (
                    secret,
                    1 if enabled else 0,
                    json.dumps(backup_codes or []),
                    int(user_id),
                ),
            )
            return cur.rowcount > 0

    def get_user_security_details(self, user_id: int) -> Optional[Dict[str, Any]]:
        with self.get_connection() as conn:
            row = conn.execute(
                """
                SELECT id, name, email, role, is_admin, email_verified, is_active, is_suspended,
                       suspended_reason, totp_secret, totp_enabled, backup_codes_json, last_login_at, created_at
                FROM users WHERE id = ?;
                """,
                (int(user_id),),
            ).fetchone()
            return dict(row) if row else None

    def delete_user_account(self, user_id: int) -> bool:
        with self.get_connection() as conn:
            cur = conn.execute("DELETE FROM users WHERE id = ?;", (int(user_id),))
            return cur.rowcount > 0

    # ==========================================
    # User Profiles & Consent Records
    # ==========================================

    def get_user_profile_extended(self, user_id: int) -> Dict[str, Any]:
        with self.get_connection() as conn:
            row = conn.execute("SELECT * FROM user_profiles WHERE user_id = ?;", (int(user_id),)).fetchone()
            if row:
                return dict(row)
            return {
                "user_id": int(user_id),
                "bio": "",
                "location": "",
                "preferred_language": "en",
                "mobility_limitations": "",
                "body_proportions_note": "",
                "experience_years": 0.0,
                "daily_goal_minutes": 20,
            }

    def upsert_user_profile_extended(self, user_id: int, fields: Dict[str, Any]) -> Dict[str, Any]:
        curr = self.get_user_profile_extended(user_id)
        merged = {
            "bio": str(fields.get("bio", curr["bio"]))[:500],
            "location": str(fields.get("location", curr["location"]))[:120],
            "preferred_language": str(fields.get("preferred_language", curr["preferred_language"]))[:10],
            "mobility_limitations": str(fields.get("mobility_limitations", curr["mobility_limitations"]))[:400],
            "body_proportions_note": str(fields.get("body_proportions_note", curr["body_proportions_note"]))[:300],
            "experience_years": float(fields.get("experience_years", curr["experience_years"])),
            "daily_goal_minutes": max(5, min(180, int(fields.get("daily_goal_minutes", curr["daily_goal_minutes"])))),
        }
        with self.get_connection() as conn:
            conn.execute(
                """
                INSERT INTO user_profiles (
                    user_id, bio, location, preferred_language, mobility_limitations,
                    body_proportions_note, experience_years, daily_goal_minutes, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(user_id) DO UPDATE SET
                    bio = excluded.bio,
                    location = excluded.location,
                    preferred_language = excluded.preferred_language,
                    mobility_limitations = excluded.mobility_limitations,
                    body_proportions_note = excluded.body_proportions_note,
                    experience_years = excluded.experience_years,
                    daily_goal_minutes = excluded.daily_goal_minutes,
                    updated_at = CURRENT_TIMESTAMP;
                """,
                (
                    int(user_id),
                    merged["bio"],
                    merged["location"],
                    merged["preferred_language"],
                    merged["mobility_limitations"],
                    merged["body_proportions_note"],
                    merged["experience_years"],
                    merged["daily_goal_minutes"],
                ),
            )
        return self.get_user_profile_extended(user_id)

    def record_user_consent(self, user_id: int, consent_type: str, granted: bool, ip_hash: str = "") -> int:
        with self.get_connection() as conn:
            cur = conn.execute(
                """
                INSERT INTO user_consent_records (user_id, consent_type, granted, ip_hash)
                VALUES (?, ?, ?, ?);
                """,
                (int(user_id), consent_type[:64], 1 if granted else 0, ip_hash[:64]),
            )
            return cur.lastrowid or 0

    # ==========================================
    # Performance Records, Activity Rollups & Goals
    # ==========================================

    def record_pose_performance(
        self,
        user_id: int,
        pose_id: int,
        accuracy_score: float,
        symmetry_score: float = 0.0,
        stability_score: float = 0.0,
        balance_score: float = 0.0,
        hold_seconds: float = 0.0,
        tracking_confidence: float = 0.0,
        mistakes: Optional[List[str]] = None,
        session_id: Optional[int] = None,
        teacher_guided: bool = False,
    ) -> int:
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        with self.get_connection() as conn:
            cur = conn.execute(
                """
                INSERT INTO pose_performance_records (
                    session_id, user_id, pose_id, accuracy_score, symmetry_score,
                    stability_score, balance_score, hold_seconds, tracking_confidence,
                    mistakes_json, teacher_guided
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    session_id,
                    int(user_id),
                    int(pose_id),
                    round(float(accuracy_score), 1),
                    round(float(symmetry_score), 1),
                    round(float(stability_score), 1),
                    round(float(balance_score), 1),
                    round(float(hold_seconds), 1),
                    round(float(tracking_confidence), 2),
                    json.dumps(mistakes or []),
                    1 if teacher_guided else 0,
                ),
            )
            rec_id = cur.lastrowid or 0
            # Update daily activity rollup
            self._upsert_daily_activity_conn(
                conn,
                user_id=int(user_id),
                activity_date=today,
                add_minutes=round(float(hold_seconds) / 60.0, 2),
                accuracy=float(accuracy_score),
                increment_session=False,
            )
            return rec_id

    def _upsert_daily_activity_conn(
        self,
        conn,
        user_id: int,
        activity_date: str,
        add_minutes: float,
        accuracy: float,
        increment_session: bool = True,
    ) -> None:
        existing = conn.execute(
            "SELECT * FROM daily_activity WHERE user_id = ? AND activity_date = ?;",
            (user_id, activity_date),
        ).fetchone()
        if existing:
            sc = existing["sessions_count"] + (1 if increment_session else 0)
            mins = round(float(existing["total_minutes"]) + float(add_minutes), 2)
            prev_n = max(1, existing["sessions_count"])
            new_avg = round(((float(existing["avg_accuracy"]) * prev_n) + accuracy) / (prev_n + 1), 1)
            best = max(float(existing["best_score"]), accuracy)
            new_goal_met = 1 if mins >= 15 else int(existing["goal_met"])
            conn.execute(
                """
                UPDATE daily_activity
                SET sessions_count = ?, total_minutes = ?, avg_accuracy = ?, best_score = ?,
                    goal_met = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?;
                """,
                (sc, mins, new_avg, best, new_goal_met, existing["id"]),
            )
        else:
            conn.execute(
                """
                INSERT INTO daily_activity (
                    user_id, activity_date, sessions_count, total_minutes, avg_accuracy, best_score, goal_met
                ) VALUES (?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    user_id,
                    activity_date,
                    1 if increment_session else 0,
                    round(add_minutes, 2),
                    round(accuracy, 1),
                    round(accuracy, 1),
                    1 if add_minutes >= 15 else 0,
                ),
            )

    def record_daily_session_activity(self, user_id: int, duration_seconds: int, avg_score: float) -> None:
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        with self.get_connection() as conn:
            self._upsert_daily_activity_conn(
                conn,
                user_id=int(user_id),
                activity_date=today,
                add_minutes=max(0.1, round(duration_seconds / 60.0, 2)),
                accuracy=float(avg_score),
                increment_session=True,
            )

    def get_customer_dashboard_data(self, user_id: int) -> Dict[str, Any]:
        """Aggregates 100% genuine customer performance metrics in a single connection."""
        uid = int(user_id)
        with self.get_connection() as conn:
            sc = conn.execute(
                """
                SELECT
                    (SELECT COUNT(*) FROM practice_sessions WHERE user_id = ?) AS total_sessions,
                    (SELECT COALESCE(AVG(average_score), 0.0) FROM practice_sessions WHERE user_id = ?) AS avg_score,
                    (SELECT COALESCE(MAX(final_score), 0.0) FROM practice_sessions WHERE user_id = ?) AS best_score,
                    (SELECT COALESCE(SUM(duration), 0) FROM practice_sessions WHERE user_id = ?) AS total_seconds,
                    (SELECT COALESCE(SUM(hold_duration), 0) FROM practice_sessions WHERE user_id = ?) AS total_hold_seconds,
                    (SELECT COUNT(*) FROM guided_session_logs WHERE user_id = ?) AS guided_cnt,
                    (SELECT COUNT(*) FROM pose_performance_records WHERE user_id = ? AND teacher_guided = 1) AS teacher_guided_cnt;
                """,
                (uid, uid, uid, uid, uid, uid, uid),
            ).fetchone()
            sessions_count = int(sc["total_sessions"] or 0) if sc else 0
            total_sec = int(sc["total_seconds"] or 0) if sc else 0
            hold_sec = int(sc["total_hold_seconds"] or 0) if sc else 0
            avg = round(float(sc["avg_score"] or 0.0), 1) if sc else 0.0
            best = round(float(sc["best_score"] or 0.0), 1) if sc else 0.0

            fav_pose = "None yet"
            if sessions_count > 0:
                fav_row = conn.execute(
                    """
                    SELECT p.name, COUNT(*) AS count
                    FROM practice_sessions ps
                    JOIN poses p ON ps.pose_id = p.id
                    WHERE ps.user_id = ?
                    GROUP BY ps.pose_id, p.id, p.name
                    ORDER BY count DESC
                    LIMIT 1;
                    """,
                    (uid,),
                ).fetchone()
                if fav_row:
                    fav_pose = fav_row["name"]

            stats = {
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

            daily_rows = conn.execute(
                """
                SELECT activity_date, sessions_count, total_minutes, avg_accuracy, best_score, goal_met
                FROM daily_activity
                WHERE user_id = ?
                ORDER BY activity_date DESC
                LIMIT 90;
                """,
                (uid,),
            ).fetchall()
            daily_list = [dict(r) for r in daily_rows]

            active_dates = sorted({d["activity_date"] for d in daily_list if d["sessions_count"] > 0 or d["total_minutes"] > 0}, reverse=True)
            if not active_dates and sessions_count > 0:
                ps_dates = conn.execute(
                    "SELECT DISTINCT substr(CAST(created_at AS TEXT), 1, 10) AS d FROM practice_sessions WHERE user_id = ? ORDER BY d DESC LIMIT 60;",
                    (uid,),
                ).fetchall()
                active_dates = [r["d"] for r in ps_dates if r["d"]]

            streak = 0
            if active_dates:
                today_d = datetime.now(timezone.utc).date()
                check_d = today_d
                date_set = set(active_dates)
                if check_d.strftime("%Y-%m-%d") not in date_set:
                    check_d = today_d - timedelta(days=1)
                while check_d.strftime("%Y-%m-%d") in date_set:
                    streak += 1
                    check_d = check_d - timedelta(days=1)

            mistake_rows = conn.execute(
                """
                SELECT f.body_part, f.message, COUNT(*) AS occurrences, AVG(f.accuracy) AS avg_acc
                FROM feedback f
                JOIN practice_sessions ps ON f.session_id = ps.id
                WHERE ps.user_id = ?
                GROUP BY f.body_part, f.message
                ORDER BY occurrences DESC
                LIMIT 8;
                """,
                (uid,),
            ).fetchall()
            frequent_mistakes = [dict(r) for r in mistake_rows]

            perf_rows = conn.execute(
                """
                SELECT ppr.*, p.name AS pose_name
                FROM pose_performance_records ppr
                JOIN poses p ON ppr.pose_id = p.id
                WHERE ppr.user_id = ?
                ORDER BY ppr.created_at DESC
                LIMIT 50;
                """,
                (uid,),
            ).fetchall()
            perf_records = [dict(r) for r in perf_rows]

            goals = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM personal_goals WHERE user_id = ? ORDER BY created_at DESC;",
                    (uid,),
                ).fetchall()
            ]
            routines = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM yoga_routines WHERE user_id = ? ORDER BY updated_at DESC LIMIT 20;",
                    (uid,),
                ).fetchall()
            ]

            pose_breakdown = [
                dict(r)
                for r in conn.execute(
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
                    (uid,),
                ).fetchall()
            ] if sessions_count > 0 else []

            progression = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT ps.id, ps.average_score, ps.final_score, ps.created_at, p.name AS pose_name
                    FROM practice_sessions ps
                    JOIN poses p ON ps.pose_id = p.id
                    WHERE ps.user_id = ?
                    ORDER BY ps.created_at ASC
                    LIMIT 30;
                    """,
                    (uid,),
                ).fetchall()
            ] if sessions_count > 0 else []

        return {
            "stats": {
                **stats,
                "streak_days": streak,
                "guided_sessions_count": int(sc["guided_cnt"] or 0) if sc else 0,
                "teacher_guided_sessions": int(sc["teacher_guided_cnt"] or 0) if sc else 0,
                "active_days_30": len([d for d in daily_list[:30] if d["sessions_count"] > 0]),
            },
            "daily_activity": daily_list,
            "progression": progression,
            "pose_breakdown": pose_breakdown,
            "frequent_mistakes": frequent_mistakes,
            "performance_records": perf_records,
            "goals": goals,
            "routines": routines,
        }

    def get_planner_user_snapshot(self, user_id: int) -> Dict[str, Any]:
        """Fetches user, stats, mobility limitations, and memory consent in one connection."""
        uid = int(user_id)
        with self.get_connection() as conn:
            row = conn.execute(
                """
                SELECT u.id, u.name, u.goal, u.experience,
                       upe.mobility_limitations,
                       cmp.memory_consent,
                       (SELECT COUNT(*) FROM practice_sessions WHERE user_id = u.id) AS total_sessions,
                       (SELECT COALESCE(AVG(average_score), 0.0) FROM practice_sessions WHERE user_id = u.id) AS avg_score
                FROM users u
                LEFT JOIN user_profiles upe ON upe.user_id = u.id
                LEFT JOIN customer_memory_preferences cmp ON cmp.user_id = u.id
                WHERE u.id = ?;
                """,
                (uid,),
            ).fetchone()
            memories: List[Dict[str, Any]] = []
            if row and row["memory_consent"]:
                mem_rows = conn.execute(
                    "SELECT category, memory_key, memory_value FROM customer_memories WHERE user_id = ?;",
                    (uid,),
                ).fetchall()
                memories = [dict(r) for r in mem_rows]
        if not row:
            return {"user": {}, "stats": {"total_sessions": 0, "avg_score": 0.0}, "limitations": "", "memories": []}
        return {
            "user": {"id": row["id"], "name": row["name"], "goal": row["goal"], "experience": row["experience"]},
            "stats": {"total_sessions": int(row["total_sessions"] or 0), "avg_score": round(float(row["avg_score"] or 0.0), 1)},
            "limitations": (row["mobility_limitations"] or "").lower(),
            "memories": memories,
        }

    def create_personal_goal(
        self,
        user_id: int,
        title: str,
        goal_type: str = "consistency",
        target_value: float = 5.0,
        unit: str = "sessions",
        deadline: Optional[str] = None,
    ) -> int:
        with self.get_connection() as conn:
            cur = conn.execute(
                """
                INSERT INTO personal_goals (user_id, title, goal_type, target_value, unit, deadline)
                VALUES (?, ?, ?, ?, ?, ?);
                """,
                (int(user_id), title[:140], goal_type[:40], float(target_value), unit[:24], deadline),
            )
            return cur.lastrowid or 0

    def delete_user_practice_records(self, user_id: int, scope: str = "all") -> Dict[str, int]:
        """Allows customers to delete their own performance records cleanly."""
        deleted = {"practice_sessions": 0, "guided_session_logs": 0, "daily_activity": 0, "pose_performance_records": 0}
        with self.get_connection() as conn:
            if scope in ("all", "sessions"):
                deleted["practice_sessions"] = conn.execute(
                    "DELETE FROM practice_sessions WHERE user_id = ?;", (int(user_id),)
                ).rowcount
                deleted["guided_session_logs"] = conn.execute(
                    "DELETE FROM guided_session_logs WHERE user_id = ?;", (int(user_id),)
                ).rowcount
                deleted["pose_performance_records"] = conn.execute(
                    "DELETE FROM pose_performance_records WHERE user_id = ?;", (int(user_id),)
                ).rowcount
                deleted["daily_activity"] = conn.execute(
                    "DELETE FROM daily_activity WHERE user_id = ?;", (int(user_id),)
                ).rowcount
            elif scope == "ai_conversations":
                deleted["ai_conversations"] = conn.execute(
                    "DELETE FROM ai_conversations WHERE user_id = ?;", (int(user_id),)
                ).rowcount
                deleted["coach_conversations"] = conn.execute(
                    "DELETE FROM coach_conversations WHERE user_id = ?;", (int(user_id),)
                ).rowcount
        return deleted

    def save_yoga_routine(
        self,
        user_id: int,
        title: str,
        exercises: List[Dict[str, Any]],
        goal: str = "General Fitness",
        level: str = "Beginner",
        focus_area: str = "Full Body",
        time_of_day: str = "anytime",
        duration_minutes: int = 20,
        created_by_id: Optional[int] = None,
    ) -> int:
        with self.get_connection() as conn:
            cur = conn.execute(
                """
                INSERT INTO yoga_routines (
                    user_id, created_by_id, title, goal, level, focus_area,
                    time_of_day, duration_minutes, exercises_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    int(user_id),
                    int(created_by_id) if created_by_id else int(user_id),
                    title[:140],
                    goal[:60],
                    level[:40],
                    focus_area[:80],
                    time_of_day[:20],
                    int(duration_minutes),
                    json.dumps(exercises),
                ),
            )
            return cur.lastrowid or 0

    def get_user_yoga_routines(self, user_id: int) -> List[Dict[str, Any]]:
        with self.get_connection() as conn:
            rows = conn.execute(
                "SELECT * FROM yoga_routines WHERE user_id = ? ORDER BY updated_at DESC;",
                (int(user_id),),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                try:
                    d["exercises"] = json.loads(d["exercises_json"])
                except Exception:
                    d["exercises"] = []
                out.append(d)
            return out

    # ==========================================
    # AI Conversations & Customer Memory (Consented)
    # ==========================================

    def get_memory_preferences(self, user_id: int) -> Dict[str, Any]:
        with self.get_connection() as conn:
            row = conn.execute(
                "SELECT * FROM customer_memory_preferences WHERE user_id = ?;",
                (int(user_id),),
            ).fetchone()
            if row:
                return dict(row)
            return {
                "user_id": int(user_id),
                "memory_consent": 0,
                "store_discomfort_notes": 1,
                "preferred_language": "en",
                "voice_gender": "female",
            }

    def set_memory_preferences(
        self,
        user_id: int,
        memory_consent: Optional[bool] = None,
        store_discomfort_notes: Optional[bool] = None,
        preferred_language: Optional[str] = None,
    ) -> Dict[str, Any]:
        curr = self.get_memory_preferences(user_id)
        mc = (1 if memory_consent else 0) if memory_consent is not None else curr["memory_consent"]
        sd = (1 if store_discomfort_notes else 0) if store_discomfort_notes is not None else curr["store_discomfort_notes"]
        lang = preferred_language if preferred_language in ("en", "kn", "hi") else curr["preferred_language"]
        with self.get_connection() as conn:
            conn.execute(
                """
                INSERT INTO customer_memory_preferences (
                    user_id, memory_consent, store_discomfort_notes, preferred_language, voice_gender, updated_at
                ) VALUES (?, ?, ?, ?, 'female', CURRENT_TIMESTAMP)
                ON CONFLICT(user_id) DO UPDATE SET
                    memory_consent = excluded.memory_consent,
                    store_discomfort_notes = excluded.store_discomfort_notes,
                    preferred_language = excluded.preferred_language,
                    updated_at = CURRENT_TIMESTAMP;
                """,
                (int(user_id), mc, sd, lang),
            )
        if memory_consent is not None:
            self.record_user_consent(user_id, "ai_memory", bool(memory_consent))
        return self.get_memory_preferences(user_id)

    def save_customer_memory(self, user_id: int, key: str, value: str, category: str = "preference", source: str = "kiki") -> bool:
        prefs = self.get_memory_preferences(user_id)
        if not prefs.get("memory_consent"):
            return False
        with self.get_connection() as conn:
            conn.execute(
                """
                INSERT INTO customer_memories (user_id, memory_key, memory_value, category, source, updated_at)
                VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(user_id, memory_key) DO UPDATE SET
                    memory_value = excluded.memory_value,
                    category = excluded.category,
                    updated_at = CURRENT_TIMESTAMP;
                """,
                (int(user_id), key[:80], value[:500], category[:40], source[:40]),
            )
        return True

    def get_customer_memories(self, user_id: int) -> List[Dict[str, Any]]:
        with self.get_connection() as conn:
            rows = conn.execute(
                "SELECT id, memory_key, memory_value, category, source, updated_at FROM customer_memories WHERE user_id = ? ORDER BY updated_at DESC;",
                (int(user_id),),
            ).fetchall()
            return [dict(r) for r in rows]

    def delete_customer_memories(self, user_id: int, memory_id: Optional[int] = None) -> int:
        with self.get_connection() as conn:
            if memory_id is not None:
                return conn.execute(
                    "DELETE FROM customer_memories WHERE id = ? AND user_id = ?;",
                    (int(memory_id), int(user_id)),
                ).rowcount
            return conn.execute("DELETE FROM customer_memories WHERE user_id = ?;", (int(user_id),)).rowcount

    def ensure_ai_conversation(self, conversation_id: str, user_id: int, title: str = "Kiki Yoga Chat", language: str = "en") -> str:
        with self.get_connection() as conn:
            row = conn.execute(
                "SELECT id, user_id FROM ai_conversations WHERE id = ?;", (conversation_id,)
            ).fetchone()
            if row:
                if int(row["user_id"]) != int(user_id):
                    raise PermissionError("Unauthorized access to AI conversation.")
                return conversation_id
            conn.execute(
                "INSERT INTO ai_conversations (id, user_id, title, language) VALUES (?, ?, ?, ?);",
                (conversation_id, int(user_id), title[:120], language[:10]),
            )
        return conversation_id

    def append_ai_message(
        self,
        conversation_id: str,
        user_id: int,
        role: str,
        content: str,
        provider: str = "local",
        model: str = "",
        intent: str = "general",
        tool_calls: Optional[List[Dict[str, Any]]] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> int:
        self.ensure_ai_conversation(conversation_id, user_id)
        return self.append_ai_message_fast(
            conversation_id, user_id, role, content, provider=provider, model=model, intent=intent,
            tool_calls=tool_calls, metadata=metadata,
        )

    def append_ai_message_fast(
        self,
        conversation_id: str,
        user_id: int,
        role: str,
        content: str,
        provider: str = "local",
        model: str = "",
        intent: str = "general",
        tool_calls: Optional[List[Dict[str, Any]]] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> int:
        """Inserts an AI message when conversation ownership is already verified."""
        with self.get_connection() as conn:
            cur = conn.execute(
                """
                INSERT INTO ai_conversation_messages (
                    conversation_id, user_id, role, content, provider, model, intent, tool_calls_json, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    conversation_id,
                    int(user_id),
                    role[:20],
                    content,
                    provider[:40],
                    model[:80],
                    intent[:60],
                    json.dumps(tool_calls or []),
                    json.dumps(metadata or {}),
                ),
            )
            conn.execute(
                "UPDATE ai_conversations SET updated_at = CURRENT_TIMESTAMP WHERE id = ?;",
                (conversation_id,),
            )
            return cur.lastrowid or 0

    def prepare_kiki_turn_snapshot(
        self,
        conversation_id: str,
        user_id: int,
        title: str = "Kiki Yoga Chat",
        language: str = "en",
        user_message: str = "",
        history_limit: int = 10,
    ) -> Dict[str, Any]:
        """Single-connection snapshot preparing Kiki history, daily tokens, and grounded user context."""
        uid = int(user_id)
        since = (datetime.now(timezone.utc) - timedelta(hours=24)).strftime("%Y-%m-%d %H:%M:%S")
        with self.get_connection() as conn:
            conv = conn.execute("SELECT id, user_id FROM ai_conversations WHERE id = ?;", (conversation_id,)).fetchone()
            if conv:
                if int(conv["user_id"]) != uid:
                    raise PermissionError("Unauthorized access to AI conversation.")
            else:
                conn.execute(
                    "INSERT INTO ai_conversations (id, user_id, title, language) VALUES (?, ?, ?, ?);",
                    (conversation_id, uid, (title or "Kiki Yoga Chat")[:120], (language or "en")[:10]),
                )

            hist_rows = conn.execute(
                """
                SELECT id, role, content, provider, model, intent, created_at
                FROM ai_conversation_messages
                WHERE conversation_id = ? AND user_id = ?
                ORDER BY id DESC
                LIMIT ?;
                """,
                (conversation_id, uid, history_limit),
            ).fetchall()
            history = [dict(r) for r in reversed(hist_rows)]

            if user_message:
                conn.execute(
                    """
                    INSERT INTO ai_conversation_messages (
                        conversation_id, user_id, role, content, provider, model, intent, tool_calls_json, metadata_json
                    ) VALUES (?, ?, 'user', ?, 'local', '', 'general', '[]', '{}');
                    """,
                    (conversation_id, uid, user_message),
                )
                conn.execute(
                    "UPDATE ai_conversations SET updated_at = CURRENT_TIMESTAMP WHERE id = ?;",
                    (conversation_id,),
                )

            tok_row = conn.execute(
                "SELECT COALESCE(SUM(tokens_used), 0) AS total_tok FROM api_usage_logs WHERE user_id = ? AND created_at >= ?;",
                (uid, since),
            ).fetchone()
            daily_tokens = int(tok_row["total_tok"] or 0) if tok_row else 0

            u_row = conn.execute(
                """
                SELECT u.id, u.name, u.experience, u.goal,
                       up.mobility_limitations,
                       pref.goal AS pref_goal, pref.duration_minutes AS pref_duration, pref.focus_area AS pref_focus,
                       cmp.memory_consent, cmp.preferred_language AS mem_lang,
                       (SELECT COUNT(*) FROM practice_sessions WHERE user_id = u.id) AS total_sessions,
                       (SELECT COALESCE(SUM(duration), 0) FROM practice_sessions WHERE user_id = u.id) AS total_seconds,
                       (SELECT COALESCE(AVG(average_score), 0.0) FROM practice_sessions WHERE user_id = u.id) AS avg_score,
                       (SELECT COALESCE(MAX(final_score), 0.0) FROM practice_sessions WHERE user_id = u.id) AS best_score,
                       (SELECT COUNT(*) FROM guided_session_logs WHERE user_id = u.id AND status = 'completed') AS completed_guided,
                       (SELECT COUNT(*) FROM guided_session_logs WHERE user_id = u.id AND status != 'completed') AS incomplete_guided
                FROM users u
                LEFT JOIN user_profiles up ON up.user_id = u.id
                LEFT JOIN user_preferences pref ON pref.user_id = u.id
                LEFT JOIN customer_memory_preferences cmp ON cmp.user_id = u.id
                WHERE u.id = ?;
                """,
                (uid,),
            ).fetchone()

            mistake_rows = conn.execute(
                """
                SELECT f.body_part, f.message, COUNT(*) AS occurrences
                FROM feedback f
                JOIN practice_sessions ps ON f.session_id = ps.id
                WHERE ps.user_id = ?
                GROUP BY f.body_part, f.message
                ORDER BY occurrences DESC
                LIMIT 3;
                """,
                (uid,),
            ).fetchall()

            saved_memories = []
            if u_row and u_row["memory_consent"]:
                m_rows = conn.execute(
                    "SELECT memory_key, memory_value, category FROM customer_memories WHERE user_id = ? ORDER BY updated_at DESC LIMIT 8;",
                    (uid,),
                ).fetchall()
                saved_memories = [{"key": r["memory_key"], "value": r["memory_value"], "category": r["category"]} for r in m_rows]

        summary = {
            "name": (u_row["name"] if u_row else None) or "Practitioner",
            "experience": (u_row["experience"] if u_row else None) or "Beginner",
            "goal": (u_row["goal"] if u_row else None) or "General Fitness",
            "total_sessions": int(u_row["total_sessions"] or 0) if u_row else 0,
            "total_minutes": round(float(u_row["total_seconds"] or 0) / 60.0, 1) if u_row else 0.0,
            "average_accuracy": round(float(u_row["avg_score"] or 0.0), 1) if u_row else 0.0,
            "best_score": round(float(u_row["best_score"] or 0.0), 1) if u_row else 0.0,
            "accuracy_trend_delta": None,
            "completed_guided_sessions": int(u_row["completed_guided"] or 0) if u_row else 0,
            "incomplete_guided_sessions": int(u_row["incomplete_guided"] or 0) if u_row else 0,
        }
        mem_data = {
            "preferences": {
                "goal": (u_row["pref_goal"] if u_row else None) or summary["goal"],
                "duration_minutes": int((u_row["pref_duration"] if u_row else None) or 20),
                "focus_area": (u_row["pref_focus"] if u_row else None) or "Full Body",
            },
            "mobility_limitations": (u_row["mobility_limitations"] if u_row else "") or "",
            "saved_memories": saved_memories,
        }
        return {
            "conversation_id": conversation_id,
            "history": history,
            "daily_tokens": daily_tokens,
            "summary": summary,
            "mistakes": {"frequent_mistakes": [dict(r) for r in mistake_rows]},
            "mem_data": mem_data,
        }

    def get_ai_conversations(self, user_id: int) -> List[Dict[str, Any]]:
        with self.get_connection() as conn:
            rows = conn.execute(
                "SELECT * FROM ai_conversations WHERE user_id = ? ORDER BY updated_at DESC LIMIT 30;",
                (int(user_id),),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_ai_messages(self, conversation_id: str, user_id: int, limit: int = 50) -> List[Dict[str, Any]]:
        with self.get_connection() as conn:
            conv = conn.execute("SELECT user_id FROM ai_conversations WHERE id = ?;", (conversation_id,)).fetchone()
            if not conv or int(conv["user_id"]) != int(user_id):
                return []
            rows = conn.execute(
                """
                SELECT id, role, content, provider, model, intent, tool_calls_json, metadata_json, created_at
                FROM ai_conversation_messages
                WHERE conversation_id = ? AND user_id = ?
                ORDER BY id ASC
                LIMIT ?;
                """,
                (conversation_id, int(user_id), limit),
            ).fetchall()
            return [dict(r) for r in rows]

    # ==========================================
    # Yoga Teacher Marketplace & Verification
    # ==========================================

    def upsert_teacher_application(self, user_id: int, payload: Dict[str, Any]) -> Dict[str, Any]:
        languages = payload.get("languages") or ["English"]
        if isinstance(languages, str):
            languages = [s.strip() for s in languages.split(",") if s.strip()]
        with self.get_connection() as conn:
            existing = conn.execute("SELECT id, verification_status FROM yoga_teacher_profiles WHERE user_id = ?;", (int(user_id),)).fetchone()
            # Re-application resets status to PENDING only if not already APPROVED (unless profile edit)
            new_status = "PENDING"
            if existing and existing["verification_status"] == "APPROVED" and payload.get("preserve_approval"):
                new_status = "APPROVED"

            if existing:
                conn.execute(
                    """
                    UPDATE yoga_teacher_profiles
                    SET full_name = ?, photo_url = ?, verified_email = ?, phone = ?,
                        contact_public_consent = ?, location = ?, languages_json = ?,
                        specialization = ?, years_experience = ?, qualifications = ?,
                        certifications = ?, bio = ?, online_available = ?, offline_available = ?,
                        consultation_available = ?, consultation_price = ?, verification_status = ?,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE user_id = ?;
                    """,
                    (
                        str(payload.get("full_name", "")).strip()[:120],
                        str(payload.get("photo_url", "")).strip()[:300],
                        str(payload.get("verified_email", "")).strip().lower()[:150],
                        str(payload.get("phone", "")).strip()[:40],
                        1 if payload.get("contact_public_consent") else 0,
                        str(payload.get("location", "")).strip()[:120],
                        json.dumps(languages),
                        str(payload.get("specialization", "Hatha & Alignment")).strip()[:150],
                        max(0, int(payload.get("years_experience", 0))),
                        str(payload.get("qualifications", "")).strip()[:500],
                        str(payload.get("certifications", "")).strip()[:500],
                        str(payload.get("bio", "")).strip()[:1500],
                        1 if payload.get("online_available", True) else 0,
                        1 if payload.get("offline_available", False) else 0,
                        1 if payload.get("consultation_available", True) else 0,
                        str(payload.get("consultation_price", "Free / Discuss directly")).strip()[:80],
                        new_status,
                        int(user_id),
                    ),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO yoga_teacher_profiles (
                        user_id, full_name, photo_url, verified_email, phone, contact_public_consent,
                        location, languages_json, specialization, years_experience, qualifications,
                        certifications, bio, online_available, offline_available, consultation_available,
                        consultation_price, verification_status
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING');
                    """,
                    (
                        int(user_id),
                        str(payload.get("full_name", "")).strip()[:120],
                        str(payload.get("photo_url", "")).strip()[:300],
                        str(payload.get("verified_email", "")).strip().lower()[:150],
                        str(payload.get("phone", "")).strip()[:40],
                        1 if payload.get("contact_public_consent") else 0,
                        str(payload.get("location", "")).strip()[:120],
                        json.dumps(languages),
                        str(payload.get("specialization", "Hatha & Alignment")).strip()[:150],
                        max(0, int(payload.get("years_experience", 0))),
                        str(payload.get("qualifications", "")).strip()[:500],
                        str(payload.get("certifications", "")).strip()[:500],
                        str(payload.get("bio", "")).strip()[:1500],
                        1 if payload.get("online_available", True) else 0,
                        1 if payload.get("offline_available", False) else 0,
                        1 if payload.get("consultation_available", True) else 0,
                        str(payload.get("consultation_price", "Free / Discuss directly")).strip()[:80],
                    ),
                )
        self.record_user_consent(user_id, "teacher_contact_public", bool(payload.get("contact_public_consent")))
        return self.get_teacher_profile_by_user(user_id) or {}

    def _hydrate_teacher_row(self, row: Any, include_private_contact: bool = False) -> Dict[str, Any]:
        d = dict(row)
        try:
            d["languages"] = json.loads(d.get("languages_json") or '["English"]')
        except Exception:
            d["languages"] = ["English"]
        # Privacy: only expose phone/email publicly if teacher explicitly consented
        if not include_private_contact and not d.get("contact_public_consent"):
            d["phone"] = ""
            d["verified_email"] = ""
        return d

    def get_teacher_profile_by_user(self, user_id: int) -> Optional[Dict[str, Any]]:
        with self.get_connection() as conn:
            row = conn.execute("SELECT * FROM yoga_teacher_profiles WHERE user_id = ?;", (int(user_id),)).fetchone()
            return self._hydrate_teacher_row(row, include_private_contact=True) if row else None

    def get_teacher_profile_by_id(self, teacher_profile_id: int, include_private: bool = False) -> Optional[Dict[str, Any]]:
        with self.get_connection() as conn:
            row = conn.execute("SELECT * FROM yoga_teacher_profiles WHERE id = ?;", (int(teacher_profile_id),)).fetchone()
            if not row:
                return None
            d = self._hydrate_teacher_row(row, include_private_contact=include_private)
            avail = conn.execute(
                "SELECT * FROM teacher_availability WHERE teacher_id = ? AND is_active = 1 ORDER BY id ASC;",
                (int(teacher_profile_id),),
            ).fetchall()
            d["availability"] = [dict(a) for a in avail]
            return d

    def search_approved_teachers(
        self,
        specialization: str = "",
        language: str = "",
        location: str = "",
        min_experience: int = 0,
        mode: str = "",
        query: str = "",
        page: int = 1,
        per_page: int = 20,
    ) -> List[Dict[str, Any]]:
        sql = "SELECT * FROM yoga_teacher_profiles WHERE verification_status = 'APPROVED'"
        params: List[Any] = []
        if specialization:
            sql += " AND LOWER(specialization) LIKE ?"
            params.append(f"%{specialization.lower()}%")
        if language:
            sql += " AND LOWER(languages_json) LIKE ?"
            params.append(f"%{language.lower()}%")
        if location:
            sql += " AND LOWER(location) LIKE ?"
            params.append(f"%{location.lower()}%")
        if min_experience > 0:
            sql += " AND years_experience >= ?"
            params.append(int(min_experience))
        if mode == "online":
            sql += " AND online_available = 1"
        elif mode == "offline":
            sql += " AND offline_available = 1"
        if query:
            q = f"%{query.lower()}%"
            sql += " AND (LOWER(full_name) LIKE ? OR LOWER(specialization) LIKE ? OR LOWER(bio) LIKE ? OR LOWER(location) LIKE ?)"
            params.extend([q, q, q, q])

        offset = max(0, (page - 1) * per_page)
        sql += " ORDER BY years_experience DESC, id ASC LIMIT ? OFFSET ?;"
        params.extend([per_page, offset])

        with self.get_connection() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
            return [self._hydrate_teacher_row(r, include_private_contact=False) for r in rows]

    def set_teacher_verification_status(
        self,
        teacher_profile_id: int,
        status: str,
        admin_user_id: int,
        reason: str = "",
    ) -> Optional[Dict[str, Any]]:
        status = status.upper()
        if status not in ("PENDING", "APPROVED", "REJECTED", "SUSPENDED", "CHANGES_REQUESTED"):
            return None
        with self.get_connection() as conn:
            row = conn.execute("SELECT user_id FROM yoga_teacher_profiles WHERE id = ?;", (int(teacher_profile_id),)).fetchone()
            if not row:
                return None
            teacher_uid = int(row["user_id"])
            conn.execute(
                """
                UPDATE yoga_teacher_profiles
                SET verification_status = ?, rejection_reason = ?, verified_by = ?, verified_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?;
                """,
                (status, reason[:400], int(admin_user_id), int(teacher_profile_id)),
            )
            if status == "APPROVED":
                conn.execute(
                    "UPDATE users SET role = CASE WHEN is_admin = 1 THEN 'admin' ELSE 'teacher' END WHERE id = ?;",
                    (teacher_uid,),
                )
            elif status in ("REJECTED", "SUSPENDED"):
                conn.execute(
                    "UPDATE users SET role = CASE WHEN is_admin = 1 THEN 'admin' ELSE 'customer' END WHERE id = ?;",
                    (teacher_uid,),
                )
        self.create_notification(
            user_id=teacher_uid,
            notif_type="teacher_verification",
            title=f"Teacher Application {status.title()}",
            body=f"Your KI.AI teacher application status is now {status}." + (f" Note: {reason}" if reason else ""),
            link_view="teacher-dashboard" if status == "APPROVED" else "teachers",
        )
        return self.get_teacher_profile_by_id(teacher_profile_id, include_private=True)

    def set_teacher_availability(self, teacher_profile_id: int, slots: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        with self.get_connection() as conn:
            conn.execute("DELETE FROM teacher_availability WHERE teacher_id = ?;", (int(teacher_profile_id),))
            for slot in slots[:21]:
                conn.execute(
                    """
                    INSERT INTO teacher_availability (teacher_id, day_of_week, start_time, end_time, mode, is_active)
                    VALUES (?, ?, ?, ?, ?, 1);
                    """,
                    (
                        int(teacher_profile_id),
                        str(slot.get("day_of_week", "Monday"))[:20],
                        str(slot.get("start_time", "08:00"))[:10],
                        str(slot.get("end_time", "10:00"))[:10],
                        str(slot.get("mode", "online"))[:16],
                    ),
                )
            rows = conn.execute("SELECT * FROM teacher_availability WHERE teacher_id = ?;", (int(teacher_profile_id),)).fetchall()
            return [dict(r) for r in rows]

    # ==========================================
    # Customer-Teacher Messaging, Reports & Appointments
    # ==========================================

    def get_or_create_dm_conversation(self, customer_id: int, teacher_user_id: int) -> Dict[str, Any]:
        with self.get_connection() as conn:
            row = conn.execute(
                "SELECT * FROM customer_teacher_conversations WHERE customer_id = ? AND teacher_id = ?;",
                (int(customer_id), int(teacher_user_id)),
            ).fetchone()
            if row:
                return dict(row)
            cur = conn.execute(
                """
                INSERT INTO customer_teacher_conversations (customer_id, teacher_id, status)
                VALUES (?, ?, 'active');
                """,
                (int(customer_id), int(teacher_user_id)),
            )
            conv_id = cur.lastrowid
            row = conn.execute("SELECT * FROM customer_teacher_conversations WHERE id = ?;", (conv_id,)).fetchone()
            return dict(row)

    def get_dm_conversation_for_participant(self, conversation_id: int, user_id: int) -> Optional[Dict[str, Any]]:
        with self.get_connection() as conn:
            row = conn.execute(
                """
                SELECT c.*, u_cust.name AS customer_name, u_teach.name AS teacher_name
                FROM customer_teacher_conversations c
                JOIN users u_cust ON c.customer_id = u_cust.id
                JOIN users u_teach ON c.teacher_id = u_teach.id
                WHERE c.id = ? AND (c.customer_id = ? OR c.teacher_id = ?);
                """,
                (int(conversation_id), int(user_id), int(user_id)),
            ).fetchone()
            return dict(row) if row else None

    def list_user_dm_conversations(self, user_id: int, search: str = "") -> List[Dict[str, Any]]:
        with self.get_connection() as conn:
            rows = conn.execute(
                """
                SELECT c.*,
                       u_cust.name AS customer_name, u_cust.avatar_url AS customer_avatar,
                       u_teach.name AS teacher_name, COALESCE(tp.photo_url, u_teach.avatar_url) AS teacher_avatar,
                       (SELECT body FROM direct_messages dm WHERE dm.conversation_id = c.id ORDER BY dm.id DESC LIMIT 1) AS last_message,
                       (SELECT COUNT(*) FROM direct_messages dm WHERE dm.conversation_id = c.id AND dm.sender_id != ? AND dm.is_read = 0) AS unread_count
                FROM customer_teacher_conversations c
                JOIN users u_cust ON c.customer_id = u_cust.id
                JOIN users u_teach ON c.teacher_id = u_teach.id
                LEFT JOIN yoga_teacher_profiles tp ON tp.user_id = c.teacher_id
                WHERE (c.customer_id = ? OR c.teacher_id = ?)
                ORDER BY c.last_message_at DESC;
                """,
                (int(user_id), int(user_id), int(user_id)),
            ).fetchall()
            out = [dict(r) for r in rows]
            if search:
                q = search.lower()
                out = [
                    r for r in out
                    if q in (r.get("customer_name") or "").lower()
                    or q in (r.get("teacher_name") or "").lower()
                    or q in (r.get("last_message") or "").lower()
                ]
            return out

    def send_dm_message(
        self,
        conversation_id: int,
        sender_id: int,
        body: str,
        attachment_url: str = "",
        attachment_name: str = "",
        shared_report_id: Optional[int] = None,
    ) -> Optional[Dict[str, Any]]:
        conv = self.get_dm_conversation_for_participant(conversation_id, sender_id)
        if not conv or conv["status"] != "active":
            return None
        with self.get_connection() as conn:
            cur = conn.execute(
                """
                INSERT INTO direct_messages (
                    conversation_id, sender_id, body, attachment_url, attachment_name, shared_report_id
                ) VALUES (?, ?, ?, ?, ?, ?);
                """,
                (
                    int(conversation_id),
                    int(sender_id),
                    body[:2000],
                    attachment_url[:300],
                    attachment_name[:120],
                    shared_report_id,
                ),
            )
            msg_id = cur.lastrowid
            conn.execute(
                "UPDATE customer_teacher_conversations SET last_message_at = CURRENT_TIMESTAMP WHERE id = ?;",
                (int(conversation_id),),
            )
            row = conn.execute("SELECT * FROM direct_messages WHERE id = ?;", (msg_id,)).fetchone()
        recipient_id = int(conv["teacher_id"]) if int(sender_id) == int(conv["customer_id"]) else int(conv["customer_id"])
        sender_name = conv["customer_name"] if int(sender_id) == int(conv["customer_id"]) else conv["teacher_name"]
        self.create_notification(
            user_id=recipient_id,
            notif_type="direct_message",
            title=f"New message from {sender_name}",
            body=body[:120],
            link_view="messages",
        )
        return dict(row) if row else None

    def get_dm_messages(
        self,
        conversation_id: int,
        user_id: int,
        mark_read: bool = True,
        limit: int = 50,
        offset: int = 0,
    ) -> Optional[List[Dict[str, Any]]]:
        conv = self.get_dm_conversation_for_participant(conversation_id, user_id)
        if not conv:
            return None
        safe_limit = max(1, min(200, int(limit)))
        safe_offset = max(0, int(offset))
        with self.get_connection() as conn:
            if mark_read:
                conn.execute(
                    """
                    UPDATE direct_messages
                    SET is_read = 1, read_at = CURRENT_TIMESTAMP
                    WHERE conversation_id = ? AND sender_id != ? AND is_read = 0;
                    """,
                    (int(conversation_id), int(user_id)),
                )
            rows = conn.execute(
                """
                SELECT dm.*, u.name AS sender_name, spr.title AS report_title, spr.report_json
                FROM direct_messages dm
                JOIN users u ON dm.sender_id = u.id
                LEFT JOIN shared_performance_reports spr ON dm.shared_report_id = spr.id AND spr.consent_granted = 1
                WHERE dm.conversation_id = ?
                ORDER BY dm.id ASC
                LIMIT ? OFFSET ?;
                """,
                (int(conversation_id), safe_limit, safe_offset),
            ).fetchall()
            return [dict(r) for r in rows]

    def share_performance_report(self, customer_id: int, teacher_user_id: int, title: str, report_data: Dict[str, Any]) -> int:
        with self.get_connection() as conn:
            cur = conn.execute(
                """
                INSERT INTO shared_performance_reports (user_id, teacher_id, title, report_json, consent_granted)
                VALUES (?, ?, ?, ?, 1);
                """,
                (int(customer_id), int(teacher_user_id), title[:140], json.dumps(report_data)),
            )
            rep_id = cur.lastrowid or 0
        self.record_user_consent(customer_id, "report_sharing", True)
        return rep_id

    def get_shared_reports_for_teacher(self, teacher_user_id: int) -> List[Dict[str, Any]]:
        with self.get_connection() as conn:
            rows = conn.execute(
                """
                SELECT spr.*, u.name AS customer_name
                FROM shared_performance_reports spr
                JOIN users u ON spr.user_id = u.id
                WHERE spr.teacher_id = ? AND spr.consent_granted = 1 AND spr.revoked_at IS NULL
                ORDER BY spr.created_at DESC;
                """,
                (int(teacher_user_id),),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                try:
                    d["report"] = json.loads(d["report_json"])
                except Exception:
                    d["report"] = {}
                out.append(d)
            return out

    def create_appointment(
        self,
        customer_id: int,
        teacher_user_id: int,
        scheduled_at: str,
        duration_minutes: int = 30,
        mode: str = "online",
        notes: str = "",
    ) -> int:
        with self.get_connection() as conn:
            cur = conn.execute(
                """
                INSERT INTO appointment_bookings (customer_id, teacher_id, scheduled_at, duration_minutes, mode, notes, status)
                VALUES (?, ?, ?, ?, ?, ?, 'requested');
                """,
                (int(customer_id), int(teacher_user_id), scheduled_at[:40], int(duration_minutes), mode[:16], notes[:500]),
            )
            appt_id = cur.lastrowid or 0
        self.create_notification(
            user_id=teacher_user_id,
            notif_type="appointment_request",
            title="New Consultation Request",
            body=f"New {mode} consultation requested for {scheduled_at}.",
            link_view="teacher-dashboard",
        )
        return appt_id

    def list_appointments(self, user_id: int, as_teacher: bool = False) -> List[Dict[str, Any]]:
        with self.get_connection() as conn:
            if as_teacher:
                rows = conn.execute(
                    """
                    SELECT a.*, uc.name AS customer_name, ut.name AS teacher_name
                    FROM appointment_bookings a
                    JOIN users uc ON a.customer_id = uc.id
                    JOIN users ut ON a.teacher_id = ut.id
                    WHERE a.teacher_id = ?
                    ORDER BY a.created_at DESC;
                    """,
                    (int(user_id),),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT a.*, uc.name AS customer_name, ut.name AS teacher_name
                    FROM appointment_bookings a
                    JOIN users uc ON a.customer_id = uc.id
                    JOIN users ut ON a.teacher_id = ut.id
                    WHERE a.customer_id = ?
                    ORDER BY a.created_at DESC;
                    """,
                    (int(user_id),),
                ).fetchall()
            return [dict(r) for r in rows]

    def update_appointment_status(self, appointment_id: int, actor_id: int, status: str) -> bool:
        if status not in ("requested", "confirmed", "completed", "cancelled"):
            return False
        with self.get_connection() as conn:
            cur = conn.execute(
                """
                UPDATE appointment_bookings
                SET status = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ? AND (teacher_id = ? OR customer_id = ?);
                """,
                (status, int(appointment_id), int(actor_id), int(actor_id)),
            )
            return cur.rowcount > 0

    def create_notification(self, user_id: int, notif_type: str, title: str, body: str, link_view: str = "home") -> int:
        with self.get_connection() as conn:
            cur = conn.execute(
                """
                INSERT INTO notifications (user_id, type, title, body, link_view)
                VALUES (?, ?, ?, ?, ?);
                """,
                (int(user_id), notif_type[:40], title[:140], body[:500], link_view[:40]),
            )
            return cur.lastrowid or 0

    def list_notifications(self, user_id: int, limit: int = 30) -> List[Dict[str, Any]]:
        with self.get_connection() as conn:
            rows = conn.execute(
                "SELECT * FROM notifications WHERE user_id = ? ORDER BY id DESC LIMIT ?;",
                (int(user_id), limit),
            ).fetchall()
            return [dict(r) for r in rows]

    def mark_notifications_read(self, user_id: int) -> int:
        with self.get_connection() as conn:
            return conn.execute("UPDATE notifications SET is_read = 1 WHERE user_id = ? AND is_read = 0;", (int(user_id),)).rowcount

    # ==========================================
    # Security Events, Audit Logs & Admin Queries
    # ==========================================

    def log_security_event(
        self,
        event_type: str,
        severity: str = "info",
        user_id: Optional[int] = None,
        ip_hash: str = "",
        endpoint: str = "",
        details: Optional[Dict[str, Any]] = None,
    ) -> int:
        try:
            with self.get_connection() as conn:
                cur = conn.execute(
                    """
                    INSERT INTO security_events (user_id, event_type, severity, ip_hash, endpoint, details_json)
                    VALUES (?, ?, ?, ?, ?, ?);
                    """,
                    (
                        int(user_id) if user_id else None,
                        event_type[:80],
                        severity[:20],
                        ip_hash[:64],
                        endpoint[:120],
                        json.dumps(details or {}),
                    ),
                )
                return cur.lastrowid or 0
        except Exception as exc:
            logger.warning("Failed to record security event: %s", exc)
            return 0

    def log_audit_action(
        self,
        actor_id: Optional[int],
        actor_role: str,
        action: str,
        target_type: str = "",
        target_id: str = "",
        details: Optional[Dict[str, Any]] = None,
    ) -> int:
        try:
            with self.get_connection() as conn:
                cur = conn.execute(
                    """
                    INSERT INTO audit_logs (actor_id, actor_role, action, target_type, target_id, details_json)
                    VALUES (?, ?, ?, ?, ?, ?);
                    """,
                    (
                        int(actor_id) if actor_id else None,
                        actor_role[:30],
                        action[:80],
                        target_type[:40],
                        str(target_id)[:64],
                        json.dumps(details or {}),
                    ),
                )
                return cur.lastrowid or 0
        except Exception as exc:
            logger.warning("Failed to record audit action: %s", exc)
            return 0

    def log_api_usage(
        self,
        endpoint: str,
        method: str,
        status_code: int,
        latency_ms: float,
        user_id: Optional[int] = None,
        provider: str = "",
        tokens_used: int = 0,
    ) -> None:
        try:
            with self.get_connection() as conn:
                conn.execute(
                    """
                    INSERT INTO api_usage_logs (user_id, endpoint, method, status_code, latency_ms, provider, tokens_used)
                    VALUES (?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        int(user_id) if user_id else None,
                        endpoint[:120],
                        method[:10],
                        int(status_code),
                        round(float(latency_ms), 2),
                        provider[:40],
                        int(tokens_used),
                    ),
                )
        except Exception:
            pass

    def check_shared_rate_limit(self, bucket_key: str, max_requests: int, window_seconds: int) -> Tuple[bool, int]:
        """Multi-worker safe sliding-window rate limit backed by PostgreSQL/SQLite."""
        now_ts = datetime.now(timezone.utc).timestamp()
        cutoff = now_ts - float(window_seconds)
        with self.get_connection() as conn:
            conn.execute("DELETE FROM rate_limits WHERE bucket_key = ? AND hit_ts < ?;", (bucket_key, cutoff))
            rows = conn.execute(
                "SELECT hit_ts FROM rate_limits WHERE bucket_key = ? ORDER BY hit_ts ASC;",
                (bucket_key,),
            ).fetchall()
            if len(rows) >= max_requests:
                oldest = float(rows[0]["hit_ts"])
                retry = max(1, int(oldest + window_seconds - now_ts) + 1)
                return False, retry
            conn.execute("INSERT INTO rate_limits (bucket_key, hit_ts) VALUES (?, ?);", (bucket_key, now_ts))
            return True, 0

    def get_daily_ai_token_usage(self, user_id: int) -> int:
        """Returns total AI tokens consumed by user in the last 24 hours."""
        with self.get_connection() as conn:
            since = (datetime.now(timezone.utc) - timedelta(hours=24)).strftime("%Y-%m-%d %H:%M:%S")
            row = conn.execute(
                "SELECT COALESCE(SUM(tokens_used), 0) AS total_tok FROM api_usage_logs WHERE user_id = ? AND created_at >= ?;",
                (int(user_id), since),
            ).fetchone()
            return int(row["total_tok"] or 0) if row else 0

    def set_teacher_certification_path(self, user_id: int, private_path: str) -> bool:
        with self.get_connection() as conn:
            cur = conn.execute(
                "UPDATE yoga_teacher_profiles SET private_cert_path = ?, updated_at = CURRENT_TIMESTAMP WHERE user_id = ?;",
                (private_path[:300], int(user_id)),
            )
            return cur.rowcount > 0

    def verify_teacher_contact(self, user_id: int, contact_kind: str, verified: bool = True) -> bool:
        val = 1 if verified else 0
        with self.get_connection() as conn:
            if contact_kind == "phone":
                cur = conn.execute(
                    "UPDATE yoga_teacher_profiles SET phone_verified = ?, updated_at = CURRENT_TIMESTAMP WHERE user_id = ?;",
                    (val, int(user_id)),
                )
            else:
                cur = conn.execute(
                    "UPDATE yoga_teacher_profiles SET email_verified_contact = ?, updated_at = CURRENT_TIMESTAMP WHERE user_id = ?;",
                    (val, int(user_id)),
                )
            return cur.rowcount > 0

    def create_teacher_review(self, teacher_profile_id: int, customer_id: int, rating: int, review_text: str) -> Tuple[bool, str]:
        """Allows a verified customer review ONLY if they interacted with the approved teacher."""
        r_val = max(1, min(5, int(rating)))
        with self.get_connection() as conn:
            prof = conn.execute(
                "SELECT id, user_id, verification_status FROM yoga_teacher_profiles WHERE id = ?;",
                (int(teacher_profile_id),),
            ).fetchone()
            if not prof or prof["verification_status"] != "APPROVED":
                return False, "Approved teacher profile not found."
            t_uid = int(prof["user_id"])
            if t_uid == int(customer_id):
                return False, "Cannot review your own profile."
            has_conv = conn.execute(
                "SELECT 1 FROM customer_teacher_conversations WHERE customer_id = ? AND teacher_id = ?;",
                (int(customer_id), t_uid),
            ).fetchone()
            has_appt = conn.execute(
                "SELECT 1 FROM appointment_bookings WHERE customer_id = ? AND teacher_id = ?;",
                (int(customer_id), t_uid),
            ).fetchone()
            if not has_conv and not has_appt:
                return False, "Reviews require a prior conversation or appointment with this teacher."

            conn.execute(
                """
                INSERT INTO teacher_reviews (teacher_profile_id, customer_id, rating, review_text)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(teacher_profile_id, customer_id) DO UPDATE SET
                    rating = excluded.rating,
                    review_text = excluded.review_text;
                """,
                (int(teacher_profile_id), int(customer_id), r_val, review_text[:800]),
            )
            return True, "Review recorded."

    def list_teacher_reviews(self, teacher_profile_id: int) -> Dict[str, Any]:
        with self.get_connection() as conn:
            rows = conn.execute(
                """
                SELECT tr.id, tr.rating, tr.review_text, tr.created_at, u.name AS customer_name
                FROM teacher_reviews tr
                JOIN users u ON tr.customer_id = u.id
                WHERE tr.teacher_profile_id = ?
                ORDER BY tr.created_at DESC LIMIT 50;
                """,
                (int(teacher_profile_id),),
            ).fetchall()
            reviews = [dict(r) for r in rows]
            avg_r = round(sum(float(r["rating"]) for r in reviews) / len(reviews), 2) if reviews else 0.0
            return {"reviews": reviews, "count": len(reviews), "average_rating": avg_r}

    def update_user_presence(self, user_id: int, show_online: Optional[bool] = None) -> None:
        with self.get_connection() as conn:
            if show_online is not None:
                conn.execute(
                    "UPDATE users SET show_online_presence = ?, last_seen_at = CURRENT_TIMESTAMP WHERE id = ?;",
                    (1 if show_online else 0, int(user_id)),
                )
            else:
                conn.execute(
                    "UPDATE users SET last_seen_at = CURRENT_TIMESTAMP WHERE id = ?;",
                    (int(user_id),),
                )

    def get_user_presence(self, target_user_id: int) -> Dict[str, Any]:
        with self.get_connection() as conn:
            row = conn.execute(
                "SELECT show_online_presence, last_seen_at FROM users WHERE id = ?;",
                (int(target_user_id),),
            ).fetchone()
            if not row or not row["show_online_presence"] or not row["last_seen_at"]:
                return {"online": None, "last_seen_at": None, "hidden_by_privacy": True}
            try:
                last_dt = datetime.strptime(str(row["last_seen_at"])[:19], "%Y-%m-%d %H:%M:%S")
                is_online = (datetime.now(timezone.utc).replace(tzinfo=None) - last_dt).total_seconds() <= 90
            except Exception:
                is_online = False
            return {"online": is_online, "last_seen_at": str(row["last_seen_at"]), "hidden_by_privacy": False}
