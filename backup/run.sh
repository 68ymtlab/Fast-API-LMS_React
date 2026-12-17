#!/bin/sh
# 定期バックアップ（backup コンテナの中で動く）。
#
# 目的: コンテナやボリュームを誤って消しても、データが残っているようにする。
#   - DB（pg_dump）を数時間ごとに、アップロード（提出物・画像）を1日ごとに、ホストのディレクトリ（/backups = ./db/backups）へ保存する。
#   - 保存先は Docker のボリュームの外（ホストのディレクトリ）。`docker compose down -v` や `docker volume rm` でも消えない。
#   - ノート機能（note の画像と SQLite。/data/note）も、アップロードと同じ間隔で取る。
#     SQLite は、書き込み中にそのまま tar に入れると壊れたコピーになるので、一貫したコピーを
#     別のファイル（periodic-note-db-<日時>.sqlite）に取る。tar（periodic-note-<日時>.tar.gz）には app.db を入れない。
#     コピーの取り方: sqlite3 があれば .backup。無ければ（このイメージは apk で足さない方針）、
#     「app.db と app.db-wal を一緒にコピーし、コピーのあとで元と同じか確かめる」を数回試す
#     （note は WAL モードなので、最新の内容の一部は app.db-wal にある。-wal があれば periodic-note-db-<日時>.sqlite-wal に保存する）。
#     どちらもできないときは、その回のノート機能のバックアップは失敗にする（壊れたかもしれないコピーを、成功として残さない）。
#     1世代（tar・.sqlite・.sqlite-wal）は、一時ディレクトリにまとめて検証してから、.sqlite-wal → .sqlite → tar の順に置く。
#     tar が、その世代が揃っている印（途中で止まって tar の無い .sqlite などは、次の回に消す）。
#   - 起動直後（= デプロイのたび）にも1回取る。
#
# 使い方:
#   lms-backup                 # 常駐（既定）。取る → 待つ → 取る … を繰り返す
#   lms-backup --once          # 1回だけ取って終わる（手動実行・テスト用）
#   lms-backup --healthcheck   # 直近のバックアップが新しければ 0（compose の healthcheck 用）
#
# 環境変数（既定値）:
#   PGHOST=db  POSTGRES_USER / POSTGRES_PASSWORD / POSTGRES_DB   接続先（db/.env の値）
#   BACKUP_INTERVAL_HOURS=4          DB を取る間隔（BACKUP_INTERVAL_SECONDS があればそちらを優先。テスト用）
#   BACKUP_UPLOADS_INTERVAL_HOURS=24 アップロードを取る間隔
#   BACKUP_KEEP_RECENT=24            直近これだけの個数は全部残す（4時間ごとなら4日分）
#   BACKUP_KEEP_DAILY_DAYS=30        それより古いものは「1日1個」を、この日数まで残す
#   BACKUP_KEEP_UPLOADS=7            アップロードのバックアップを残す個数
#   BACKUP_DB_WAIT_TRIES=24          DB の起動を待つ回数（5秒ごと。既定で最大約2分。テスト用に短くできる）
#
# 安全のための決まり:
#   - 新しいバックアップが検証を通るまで、古いものは消さない（失敗しても、あるものは残る）
#   - users が 0 件のDB（空のDBに作り直された等）は、バックアップしない・古いものも消さない
#     （空のバックアップで、正常なバックアップが押し出されるのを防ぐ）
#   - 取れたファイルは、ホスト側の /backups の所有者の持ち物（権限 600）にする（ホストのユーザーが復元に使えるように）
set -u

BACKUP_DIR="${BACKUP_DIR:-/backups}"
UPLOADS_DIR="${UPLOADS_DIR:-/data/uploads}"
NOTE_DIR="${NOTE_DIR:-/data/note}"
INTERVAL_HOURS="${BACKUP_INTERVAL_HOURS:-4}"
INTERVAL_SECONDS="${BACKUP_INTERVAL_SECONDS:-$((INTERVAL_HOURS * 3600))}"
UPLOADS_INTERVAL_HOURS="${BACKUP_UPLOADS_INTERVAL_HOURS:-24}"
KEEP_RECENT="${BACKUP_KEEP_RECENT:-24}"
KEEP_DAILY_DAYS="${BACKUP_KEEP_DAILY_DAYS:-30}"
KEEP_UPLOADS="${BACKUP_KEEP_UPLOADS:-7}"
DB_WAIT_TRIES="${BACKUP_DB_WAIT_TRIES:-24}"

export PGHOST="${PGHOST:-db}"
export PGUSER="${POSTGRES_USER:-postgres}"
export PGPASSWORD="${POSTGRES_PASSWORD:-}"
export PGDATABASE="${POSTGRES_DB:-${POSTGRES_USER:-postgres}}"

umask 077
STARTED_MARK="/tmp/lms-backup-started"
STATUS_FILE="$BACKUP_DIR/.periodic-status"

log() { echo "[$(date -u '+%Y-%m-%d %H:%M:%S')Z] $*"; }

# ---- ヘルスチェック: 直近の DB バックアップが新しいか ----
healthcheck() {
    newest="$(ls -1t "$BACKUP_DIR"/periodic-db-*.sql.gz 2>/dev/null | head -1)"
    # 許容: 間隔の2倍 + 30分
    limit_min=$(( (INTERVAL_SECONDS * 2) / 60 + 30 ))
    if [ -n "$newest" ] && [ -n "$(find "$newest" -mmin "-$limit_min" 2>/dev/null)" ]; then
        exit 0
    fi
    # まだ1つも取れていなくても、起動から30分以内なら待つ（DB の起動待ちなど）
    if [ -z "$newest" ] && [ -f "$STARTED_MARK" ] && [ -n "$(find "$STARTED_MARK" -mmin -30 2>/dev/null)" ]; then
        exit 0
    fi
    echo "直近の DB バックアップが ${limit_min} 分より古い、または無い: ${newest:-なし}" >&2
    exit 1
}

if [ "${1:-}" = "--healthcheck" ]; then
    healthcheck
fi

# ---- 共通 ----
# 取れたファイルを、ホスト側のディレクトリの所有者の持ち物にする（コンテナは root で動くため）
fix_owner() {
    owner="$(stat -c '%u:%g' "$BACKUP_DIR" 2>/dev/null || echo '')"
    [ -n "$owner" ] && chown "$owner" "$1" 2>/dev/null
    chmod 600 "$1" 2>/dev/null
    return 0
}

write_status() {
    {
        echo "updated_at=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
        echo "db=${LAST_DB_RESULT:-unknown}"
        echo "uploads=${LAST_UPLOADS_RESULT:-unknown}"
        echo "note=${LAST_NOTE_RESULT:-unknown}"
    } > "$STATUS_FILE.tmp" 2>/dev/null && mv "$STATUS_FILE.tmp" "$STATUS_FILE" 2>/dev/null
    fix_owner "$STATUS_FILE"
    return 0
}

# 日付（YYYYMMDD）を、ファイル名 periodic-xxx-YYYYMMDD-HHMMSS.* から取り出す
file_day() { echo "$1" | sed -E 's/.*-([0-9]{8})-[0-9]{6}\..*/\1/'; }

# 世代管理: 新しい順に、直近 KEEP_RECENT 個は全部残す。それより古いものは「1日1個（その日の最新）」を KEEP_DAILY_DAYS 日分だけ残す。
rotate_db() {
    cutoff="$(date -u -d "@$(( $(date +%s) - KEEP_DAILY_DAYS * 86400 ))" +%Y%m%d 2>/dev/null || echo 00000000)"
    i=0
    last_day=""
    for f in $(ls -1 "$BACKUP_DIR"/periodic-db-*.sql.gz 2>/dev/null | sort -r); do
        i=$((i + 1))
        [ "$i" -le "$KEEP_RECENT" ] && continue
        d="$(file_day "$f")"
        if [ "$d" != "$last_day" ] && [ "$d" -ge "$cutoff" ] 2>/dev/null; then
            last_day="$d"   # この日の最新を残す
        else
            rm -f "$f"
        fi
    done
}

rotate_uploads() {
    ls -1t "$BACKUP_DIR"/periodic-uploads-*.tar.gz 2>/dev/null | tail -n +"$((KEEP_UPLOADS + 1))" | while read -r old; do rm -f "$old"; done
}

# ---- DB ----
backup_db() {
    ts="$(date -u +%Y%m%d-%H%M%S)"
    tmp="$BACKUP_DIR/.periodic-db-$ts.sql.tmp"
    final="$BACKUP_DIR/periodic-db-$ts.sql.gz"
    trap 'rm -f "$tmp" "$tmp.gz"' EXIT

    n=0
    until pg_isready -q -t 5; do
        n=$((n + 1))
        if [ "$n" -ge "$DB_WAIT_TRIES" ]; then LAST_DB_RESULT="error: DB に接続できない"; log "[ERROR] DB に接続できません（$PGHOST）"; return 1; fi
        sleep 5
    done

    if ! pg_dump --clean --if-exists > "$tmp" 2> "$tmp.err"; then
        LAST_DB_RESULT="error: pg_dump 失敗"; log "[ERROR] pg_dump に失敗しました: $(tr '\n' ' ' < "$tmp.err" | cut -c1-200)"; rm -f "$tmp" "$tmp.err"; return 1
    fi
    rm -f "$tmp.err"
    if ! grep -q "PostgreSQL database dump" "$tmp" || ! grep -q "PostgreSQL database dump complete" "$tmp"; then
        LAST_DB_RESULT="error: ダンプが不正"; log "[ERROR] ダンプの内容が不正です（ヘッダまたは終端が無い）"; rm -f "$tmp"; return 1
    fi
    if ! grep -q "CREATE TABLE public.users" "$tmp"; then
        LAST_DB_RESULT="error: users テーブルが無い"; log "[ERROR] ダンプに users テーブルがありません（空のDB・別のDBの可能性）。バックアップせず、古いものも消しません"; rm -f "$tmp"; return 1
    fi
    users="$(psql -tAc 'SELECT count(*) FROM public.users' 2>/dev/null | tr -d '[:space:]')"
    case "$users" in
        ''|*[!0-9]*) LAST_DB_RESULT="error: users 件数を取得できない"; log "[ERROR] users の件数を確認できません"; rm -f "$tmp"; return 1 ;;
    esac
    if [ "$users" = "0" ]; then
        LAST_DB_RESULT="error: users が 0 件"; log "[ERROR] users が 0 件です。空のDBに作り直された可能性があります。バックアップせず、古いものも消しません"; rm -f "$tmp"; return 1
    fi
    if ! gzip "$tmp" || ! gzip -t "$tmp.gz"; then
        LAST_DB_RESULT="error: 圧縮に失敗"; log "[ERROR] 圧縮に失敗しました"; rm -f "$tmp" "$tmp.gz"; return 1
    fi
    mv "$tmp.gz" "$final" && fix_owner "$final"
    trap - EXIT
    LAST_DB_RESULT="ok: $(basename "$final") users=${users}"
    log "[OK] DB: $final ($(du -h "$final" | cut -f1), users ${users} 件)"
    rotate_db
    return 0
}

# ---- アップロード ----
uploads_due() {
    newest="$(ls -1t "$BACKUP_DIR"/periodic-uploads-*.tar.gz 2>/dev/null | head -1)"
    [ -z "$newest" ] && return 0
    [ -z "$(find "$newest" -mmin "-$((UPLOADS_INTERVAL_HOURS * 60))" 2>/dev/null)" ]
}

backup_uploads() {
    if [ ! -d "$UPLOADS_DIR" ]; then
        LAST_UPLOADS_RESULT="skipped: $UPLOADS_DIR が無い"; log "[WARN] $UPLOADS_DIR が無いので、アップロードのバックアップをスキップします"; return 0
    fi
    ts="$(date -u +%Y%m%d-%H%M%S)"
    tmp="$BACKUP_DIR/.periodic-uploads-$ts.tar.gz.tmp"
    final="$BACKUP_DIR/periodic-uploads-$ts.tar.gz"
    if ! tar czf "$tmp" -C "$UPLOADS_DIR" . 2>/dev/null || ! tar tzf "$tmp" >/dev/null 2>&1; then
        LAST_UPLOADS_RESULT="error: tar 失敗"; log "[ERROR] アップロードのバックアップに失敗しました"; rm -f "$tmp"; return 1
    fi
    mv "$tmp" "$final" && fix_owner "$final"
    LAST_UPLOADS_RESULT="ok: $(basename "$final")"
    log "[OK] アップロード: $final ($(du -h "$final" | cut -f1))"
    rotate_uploads
    return 0
}

# ---- ノート機能（note の画像と SQLite）----
note_due() {
    newest="$(ls -1t "$BACKUP_DIR"/periodic-note-*.tar.gz 2>/dev/null | head -1)"
    [ -z "$newest" ] && return 0
    [ -z "$(find "$newest" -mmin "-$((UPLOADS_INTERVAL_HOURS * 60))" 2>/dev/null)" ]
}

# ノートの1世代の日時(periodic-note-<日時>.tar.gz の <日時>)
note_ts() { basename "$1" .tar.gz | sed 's/^periodic-note-//'; }

rotate_note() {
    ls -1t "$BACKUP_DIR"/periodic-note-*.tar.gz 2>/dev/null | tail -n +"$((KEEP_UPLOADS + 1))" | while read -r old; do
        t="$(note_ts "$old")"
        rm -f "$old" "$BACKUP_DIR/periodic-note-db-$t.sqlite" "$BACKUP_DIR/periodic-note-db-$t.sqlite-wal"
    done
}

# 途中で止まった世代の後片付け: 作業用の一時ディレクトリと、tar の無い .sqlite / .sqlite-wal を消す
cleanup_note_partial() {
    for d in "$BACKUP_DIR"/.periodic-note-*.tmp; do
        [ -e "$d" ] && rm -rf "$d"
    done
    for f in "$BACKUP_DIR"/periodic-note-db-*.sqlite "$BACKUP_DIR"/periodic-note-db-*.sqlite-wal; do
        [ -e "$f" ] || continue
        t="$(basename "$f" | sed -E 's/^periodic-note-db-(.*)\.sqlite(-wal)?$/\1/')"
        if [ ! -f "$BACKUP_DIR/periodic-note-$t.tar.gz" ]; then
            log "[WARN] 揃っていないノート機能のバックアップを消します: $(basename "$f")"
            rm -f "$f"
        fi
    done
}

# sqlite3 が無いときの、一貫したコピー。app.db と app.db-wal を一緒にコピーし、
# コピーのあとで、どちらも元と同じ（その間に書き込みが無かった）なら成功。-wal があれば "$dst-wal" に置く
copy_sqlite_stable() {
    src="$1"; dst="$2"; n=0
    while [ "$n" -lt 5 ]; do
        n=$((n + 1))
        rm -f "$dst" "$dst-wal"
        if [ -e "$src-journal" ]; then sleep 1; continue; fi        # 古い方式(journal)の書き込みの途中
        cp "$src" "$dst" 2>/dev/null || return 1
        if [ -e "$src-wal" ]; then cp "$src-wal" "$dst-wal" 2>/dev/null || { sleep 1; continue; }; fi
        if [ ! -e "$src-journal" ] && cmp -s "$src" "$dst" \
            && { { [ -e "$src-wal" ] && [ -e "$dst-wal" ] && cmp -s "$src-wal" "$dst-wal"; } \
                 || { [ ! -e "$src-wal" ] && [ ! -e "$dst-wal" ]; }; } \
            && [ "$(head -c 15 "$dst")" = "SQLite format 3" ]; then
            return 0
        fi
        sleep 1
    done
    rm -f "$dst" "$dst-wal"
    return 1
}

backup_note() {
    cleanup_note_partial
    if [ ! -d "$NOTE_DIR" ]; then
        LAST_NOTE_RESULT="skipped: $NOTE_DIR が無い"; log "[WARN] $NOTE_DIR が無いので、ノート機能のバックアップをスキップします"; return 0
    fi
    ts="$(date -u +%Y%m%d-%H%M%S)"
    work="$BACKUP_DIR/.periodic-note-$ts.tmp"     # 1世代を、ここにまとめて作り、検証してから置く
    final="$BACKUP_DIR/periodic-note-$ts.tar.gz"
    dbfinal="$BACKUP_DIR/periodic-note-db-$ts.sqlite"
    fail_note() { LAST_NOTE_RESULT="error: $1"; log "[ERROR] ノート機能のバックアップに失敗しました（$1）。古いものは残します"; rm -rf "$work"; return 1; }
    rm -rf "$work"
    mkdir -p "$work" || { LAST_NOTE_RESULT="error: 作業用ディレクトリを作れない"; log "[ERROR] $work を作れません"; return 1; }

    # SQLite（app.db）は、一貫したコピーを取る。取れなければ、この回は失敗にする
    if [ -f "$NOTE_DIR/app.db" ]; then
        if command -v sqlite3 >/dev/null 2>&1 \
            && sqlite3 -readonly "$NOTE_DIR/app.db" ".backup '$work/db.sqlite'" 2>/dev/null \
            && [ "$(sqlite3 "$work/db.sqlite" 'PRAGMA integrity_check;' 2>/dev/null)" = "ok" ]; then
            :
        else
            rm -f "$work/db.sqlite" "$work/db.sqlite-wal"
            copy_sqlite_stable "$NOTE_DIR/app.db" "$work/db.sqlite" || { fail_note "SQLite の一貫したコピーを取れない（書き込みが続いている可能性）"; return 1; }
        fi
        [ "$(head -c 15 "$work/db.sqlite")" = "SQLite format 3" ] || { fail_note "SQLite のコピーが不正"; return 1; }
    fi
    # 画像など（app.db とその付属ファイルは入れない）
    if ! tar czf "$work/files.tar.gz" --exclude=./app.db --exclude=./app.db-journal --exclude=./app.db-wal --exclude=./app.db-shm \
            -C "$NOTE_DIR" . 2>/dev/null || ! tar tzf "$work/files.tar.gz" >/dev/null 2>&1; then
        fail_note "tar 失敗"; return 1
    fi

    # 確定: .sqlite-wal → .sqlite → tar の順に置く（tar が、この世代が揃った印）。途中で失敗したら、置いた分を戻す
    if [ -f "$work/db.sqlite-wal" ]; then
        mv "$work/db.sqlite-wal" "$dbfinal-wal" || { rm -f "$dbfinal-wal"; fail_note "置けない"; return 1; }
    fi
    if [ -f "$work/db.sqlite" ]; then
        mv "$work/db.sqlite" "$dbfinal" || { rm -f "$dbfinal" "$dbfinal-wal"; fail_note "置けない"; return 1; }
    fi
    mv "$work/files.tar.gz" "$final" || { rm -f "$final" "$dbfinal" "$dbfinal-wal"; fail_note "置けない"; return 1; }
    rm -rf "$work"
    for f in "$dbfinal-wal" "$dbfinal" "$final"; do [ -f "$f" ] && fix_owner "$f"; done
    LAST_NOTE_RESULT="ok: $(basename "$final")"
    log "[OK] ノート機能: $final ($(du -h "$final" | cut -f1))$( [ -f "$dbfinal" ] && echo " + $(basename "$dbfinal")")"
    rotate_note
    return 0
}

cycle() {
    rc=0
    backup_db || rc=1
    if uploads_due; then backup_uploads || rc=1; fi
    if note_due; then backup_note || rc=1; fi
    write_status
    return "$rc"
}

mkdir -p "$BACKUP_DIR"
: > "$STARTED_MARK"

if [ "${1:-}" = "--once" ]; then
    cycle
    exit $?
fi

log "定期バックアップを開始します（DB: ${INTERVAL_SECONDS} 秒ごと、アップロード・ノート機能: ${UPLOADS_INTERVAL_HOURS} 時間ごと、保存先: $BACKUP_DIR）"
trap 'log "停止します"; exit 0' TERM INT
while true; do
    cycle || log "[WARN] このサイクルは失敗しました。次の周期で再試行します"
    sleep "$INTERVAL_SECONDS" &
    wait $!
done