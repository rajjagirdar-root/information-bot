import sqlite3
import urllib.request
import json
import time

HN_API_BASE = "https://hacker-news.firebaseio.com/v0"
TOP_STORIES_URL = f"{HN_API_BASE}/topstories.json"
ITEM_URL = f"{HN_API_BASE}/item/{{item_id}}.json"
DB_PATH = "hn_stories.db"
TOP_N = 30


def fetch_json(url: str):
    with urllib.request.urlopen(url) as response:
        return json.loads(response.read().decode())


def init_db(conn: sqlite3.Connection) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS stories (
            id INTEGER PRIMARY KEY,
            title TEXT,
            url TEXT,
            score INTEGER,
            by TEXT,
            descendants INTEGER,
            time INTEGER,
            collected_at INTEGER
        )
    """)
    conn.commit()


def upsert_story(conn: sqlite3.Connection, story: dict, collected_at: int) -> None:
    conn.execute("""
        INSERT INTO stories (id, title, url, score, by, descendants, time, collected_at)
        VALUES (:id, :title, :url, :score, :by, :descendants, :time, :collected_at)
        ON CONFLICT(id) DO UPDATE SET
            title = excluded.title,
            url = excluded.url,
            score = excluded.score,
            by = excluded.by,
            descendants = excluded.descendants,
            time = excluded.time,
            collected_at = excluded.collected_at
    """, {
        "id": story.get("id"),
        "title": story.get("title"),
        "url": story.get("url"),
        "score": story.get("score"),
        "by": story.get("by"),
        "descendants": story.get("descendants", 0),
        "time": story.get("time"),
        "collected_at": collected_at,
    })


def collect(db_path: str = DB_PATH, top_n: int = TOP_N) -> list[dict]:
    top_ids = fetch_json(TOP_STORIES_URL)[:top_n]

    stories = []
    for item_id in top_ids:
        story = fetch_json(ITEM_URL.format(item_id=item_id))
        if story:
            stories.append(story)

    collected_at = int(time.time())

    with sqlite3.connect(db_path) as conn:
        init_db(conn)
        for story in stories:
            upsert_story(conn, story, collected_at)
        conn.commit()

    return stories


if __name__ == "__main__":
    stories = collect()
    print(f"Collected {len(stories)} stories into {DB_PATH}")
    for i, s in enumerate(stories, 1):
        print(f"{i:2}. [{s.get('score', 0):4}] {s.get('title', '')}")
