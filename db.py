import os
from datetime import datetime, timezone
from motor.motor_asyncio import AsyncIOMotorClient
from dotenv import load_dotenv

load_dotenv()

client = AsyncIOMotorClient(os.getenv("MONGO_URI"))
db = client["videovault_db"]

users_col = db["users"]
videos_col = db["videos"]
unlocks_col = db["unlocks"]
trending_col = db["trending_logs"]
bot_msgs_col = db["bot_messages"]
settings_col = db["settings"]

# Lightweight Collections
analytics_col = db["ad_analytics"]
requests_col = db["video_requests"]
support_col = db["support_tickets"]
chat_col = db["chat_messages"]
activity_col = db["live_activity"]
plugins_data_col = db["plugins_data"]

DEFAULT_SETTINGS = {
    "_id": "global",
    "app_name": "VideoVault",
    "welcome_notice": "✨ প্রিমিয়াম মুভি ও ভিডিও লাইব্রেরিতে আপনাকে স্বাগতম!",
    "monetag_zone_id": "",
    "direct_links": [],
    "ad_timer": 15,
    "unlock_expiry_hours": 24,
    "vip_coin_price": 50,
    "unlock_all_coin_price": 30,
    "daily_coin_reward": 10,
    "referral_coin_reward": 20,
    "auto_delete_hours": 6,
    "force_channels": [],
    "notification_channel_id": "",
    "watch_btn_text": "🟢 Watch Now",
    "tutorial_btn_text": "🟡 কিভাবে ভিডিও দেখবেন?",
    "tutorial_btn_url": "",
    "custom_btn_text": "🔵 আমাদের চ্যানেলে জয়েন করুন",
    "custom_btn_url": "",
    "main_channel_name": "🔵 মেইন চ্যানেল",
    "main_channel_url": "",
    "request_channel_name": "🟡 রিকোয়েস্ট চ্যানেল",
    "request_channel_url": "",
    "maintenance_mode": False,
    "maintenance_msg": "🔧 সার্ভার ও নতুন ফিচার আপডেট চলছে! অনুগ্রহ করে কিছুক্ষণ পর আবার চেষ্টা করুন।",
    "share_unlock_enabled": True,
    "backup_bot_token": "",
    "wakeup_days": 3,
    "contest_prize": "👑 সেরা ৩ জন পাবে ১ মাসের ফ্রি VIP!",
    "contest_end_date": "",
    "tasks": [],
    "categories": [
        {"id": "movies", "name": "Movies", "is_18": False},
        {"id": "web_series", "name": "Web Series", "is_18": False},
        {"id": "bangla", "name": "Bangla", "is_18": False},
        {"id": "hindi", "name": "Hindi", "is_18": False},
        {"id": "south", "name": "South", "is_18": False},
        {"id": "hollywood", "name": "Hollywood", "is_18": False},
        {"id": "18plus", "name": "18+", "is_18": True}
    ],
    "chat_enabled": True,
    "chat_slow_seconds": 10,
    "auto_repost_enabled": False,
    "repost_inactive_days": 7,
    "repost_daily_limit": 2,
    "repost_max_count": 2,
    # Viral, Revenue & Banner/Native Ad Settings
    "welcome_bonus_coins": 20,
    "friend_commission_coins": 2,
    "ads_for_all_parts": 3,
    "invites_for_vip": 3,
    "banner_ad_code": "",
    "banner_placement": "top_detail",
    "native_ad_code": "",
    "native_placement": "feed",
    "ad_every_n_videos": 5,
    "free_hour_enabled": False,
    "free_hour_start": "21:00",
    "free_hour_duration": 30,
    "mystery_box_enabled": True,
    # Smart AI Live Chat Settings
    "ai_chat_enabled": True,
    "ai_bot_name": "তানহা",
    "ai_bot_avatar": "",
    "ai_bot_style": "মিষ্টি, মজার ও হালকা রোমান্টিক",
    "ai_cooldown_sec": 8,
    "groq_api_keys": [],
    # Universal Plugin Configurations
    "plugins_config": {}
}

async def init_db():
    await users_col.create_index("user_id", unique=True)
    await users_col.create_index([("weekly_refs", -1)])
    await users_col.create_index("last_active")
    await users_col.create_index("is_blocked")
    await users_col.create_index("country_code")

    await videos_col.create_index([("created_at", -1)])
    await videos_col.create_index("serial_num")
    await videos_col.create_index([("is_published", 1), ("publish_at", 1)])
    await videos_col.create_index([("is_published", 1), ("is_18", 1), ("category", 1), ("created_at", -1)])
    await videos_col.create_index([("is_published", 1), ("is_18", 1), ("content_type", 1), ("created_at", -1)])
    await videos_col.create_index([("is_published", 1), ("repost_count", 1), ("last_viewed_at", 1), ("created_at", 1)])
    await videos_col.create_index([("title", "text")])

    await unlocks_col.create_index([("user_id", 1), ("video_id", 1), ("part_num", 1)])
    await unlocks_col.create_index("expires_at", expireAfterSeconds=0)

    await trending_col.create_index("created_at", expireAfterSeconds=86400)
    await bot_msgs_col.create_index("delete_at")

    await analytics_col.create_index("date", unique=True)
    await requests_col.create_index([("created_at", -1)])
    await support_col.create_index("admin_msg_id")
    await support_col.create_index("created_at", expireAfterSeconds=604800)

    await chat_col.create_index([("created_at", -1)])
    await chat_col.create_index("created_at", expireAfterSeconds=172800)

    await activity_col.create_index([("created_at", -1)])
    await activity_col.create_index("created_at", expireAfterSeconds=86400)

    await plugins_data_col.create_index([("plugin_id", 1), ("key", 1)], unique=True)

    if not await settings_col.find_one({"_id": "global"}):
        await settings_col.insert_one(DEFAULT_SETTINGS.copy())

    last_doc = await videos_col.find_one({"serial_num": {"$exists": True}}, sort=[("serial_num", -1)])
    next_num = (last_doc["serial_num"] + 1) if last_doc else 1
    async for v in videos_col.find({"serial_num": {"$exists": False}}).sort("created_at", 1):
        await videos_col.update_one({"_id": v["_id"]}, {"$set": {"serial_num": next_num}})
        next_num += 1

async def get_settings():
    doc = await settings_col.find_one({"_id": "global"})
    merged = DEFAULT_SETTINGS.copy()
    if doc:
        merged.update(doc)
    if not isinstance(merged.get("plugins_config"), dict):
        merged["plugins_config"] = {}
    return merged
