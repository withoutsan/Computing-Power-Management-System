"""All wallet writes and the corresponding rental changes share a transaction."""
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP

HOUR = timedelta(hours=1)
CENT = Decimal("0.01")


def ensure_account(c, uid):
    row = c.execute("""INSERT INTO wallet_accounts(user_id,balance)
        SELECT id,opening_balance FROM users WHERE id=%s ON CONFLICT DO NOTHING
        RETURNING balance""", (uid,)).fetchone()
    if row:
        c.execute("""INSERT INTO wallet_transactions
            (user_id,category,amount,description,balance_after,event_key)
            VALUES(%s,'opening',%s,'初始余额',%s,%s)""",
            (uid, row["balance"], row["balance"], f"opening:{uid}"))


def initialize_wallets(c):
    if not c.execute("""INSERT INTO demo_batches VALUES ('wallet-ledger-v1')
            ON CONFLICT DO NOTHING RETURNING name""").fetchone():
        return
    c.execute("LOCK TABLE users, rentals, devices, bills IN SHARE ROW EXCLUSIVE MODE")
    c.execute("INSERT INTO wallet_accounts(user_id) SELECT id FROM users")
    # Imported bills have timestamps but no reliable historical balance snapshots.
    c.execute("""INSERT INTO wallet_transactions
            (user_id,category,amount,description,event_key,created)
        SELECT id,'opening',opening_balance,'初始余额','opening:'||id,
            least(wallet_opened,(SELECT min(created) FROM bills)-interval '1 second') FROM users""")
    c.execute("""INSERT INTO wallet_transactions
            (user_id,rental,category,amount,description,event_key,created)
        SELECT r.renter,r.id,'expense',-b.amount,'租用支出','expense:'||r.id,b.created
            FROM bills b JOIN rentals r ON r.id=b.rental
        UNION ALL
        SELECT d.owner,r.id,'income',b.amount,'出租收入','income:'||r.id,b.created
            FROM bills b JOIN rentals r ON r.id=b.rental JOIN devices d ON d.id=r.device""")
    for user in c.execute("""SELECT u.id,u.name,sum(t.amount) AS net FROM users u
            JOIN wallet_transactions t ON t.user_id=u.id GROUP BY u.id""").fetchall():
        uid, net = user["id"], user["net"]
        demo = user["name"] in ("member", "studio")
        credit = Decimal("1000.00") if demo else Decimal(0)
        if net + credit < 0:
            # Other datasets can have larger historical deficits.
            credit = -net
        balance = net + credit
        c.execute("UPDATE wallet_accounts SET balance=%s WHERE user_id=%s", (balance, uid))
        if credit:
            c.execute("""INSERT INTO wallet_transactions
                (user_id,category,amount,description,balance_after,event_key) VALUES(%s,%s,%s,%s,%s,%s)""",
                (uid, "topup" if demo else "adjustment", credit,
                 "模拟充值 · 演示账户" if demo else "历史余额补正", balance, f"migration:{uid}"))
    # Bring any old open-ended leases under hourly billing on the first sweep.
    c.execute("""UPDATE rentals SET funded_until=starts WHERE state='reserved'
        AND on_demand AND funded_until IS NULL""")


def account(c, uid):
    # A single snapshot keeps totals and the latest movements consistent.
    return c.execute("""SELECT a.balance,
        coalesce(sum(t.amount) FILTER (WHERE t.category='income'),0) AS income,
        -coalesce(sum(t.amount) FILTER (WHERE t.category IN ('charge','expense','refund')),0) AS spending,
        coalesce(sum(t.amount) FILTER (WHERE t.category='topup'),0) AS topups,
        (SELECT coalesce(sum(prepaid),0) FROM rentals WHERE renter=a.user_id AND state='reserved') AS prepaid,
        coalesce(json_agg(json_build_object('id',t.id,'rental',t.rental,'category',t.category,
            'amount',t.amount,'description',t.description,'created',t.created,'balance_after',t.balance_after,
            'device',r.device,'model',d.model) ORDER BY t.created DESC,t.id DESC)
            FILTER (WHERE t.id IS NOT NULL),'[]') AS transactions
        FROM wallet_accounts a LEFT JOIN wallet_transactions t ON t.user_id=a.user_id
        LEFT JOIN rentals r ON r.id=t.rental LEFT JOIN devices d ON d.id=r.device
        WHERE a.user_id=%s GROUP BY a.user_id""", (uid,)).fetchone()


def post(c, uid, category, amount, description, key, rental=None):
    """Serialize duplicate requests before testing the key, even across workers."""
    c.execute("SELECT user_id FROM wallet_accounts WHERE user_id=%s FOR UPDATE", (uid,))
    old = c.execute("SELECT amount,balance_after FROM wallet_transactions WHERE event_key=%s",
                    (key,)).fetchone()
    if old:
        if old["amount"] != amount:
            raise ValueError("同一笔请求的金额不一致")
        return old["balance_after"]
    row = c.execute("""UPDATE wallet_accounts SET balance=balance+%s,updated=clock_timestamp()
        WHERE user_id=%s AND balance+%s>=0 RETURNING balance""", (amount, uid, amount)).fetchone()
    if not row:
        return None
    c.execute("""INSERT INTO wallet_transactions
        (user_id,rental,category,amount,description,balance_after,event_key)
        VALUES(%s,%s,%s,%s,%s,%s,%s)""",
        (uid, rental, category, amount, description, row["balance"], key))
    return row["balance"]


def fund_hour(c, r):
    hour = int(r["prepaid"] / r["rate"]) + 1
    balance = post(c, r["renter"], "charge", -r["rate"], f"第 {hour} 小时预扣",
                   f"charge:{r['id']}:{hour}", r["id"])
    if balance is None:
        return False
    r["funded_until"] = (r["funded_until"] or r["starts"]) + HOUR
    r["prepaid"] += r["rate"]
    c.execute("UPDATE rentals SET funded_until=%s, prepaid=%s WHERE id=%s",
              (r["funded_until"], r["prepaid"], r["id"]))
    return True


def process(c, r, now, manual=False):
    """The caller holds the lease lock. Handle all missed boundaries before settling."""
    if r["state"] != "reserved" or now < r["starts"]:
        return False
    owner = c.execute("SELECT owner FROM devices WHERE id=%s", (r["device"],)).fetchone()["owner"]
    # Lock both wallets in a stable order when two users rent from one another.
    c.execute("""SELECT user_id FROM wallet_accounts WHERE user_id IN (%s,%s)
                 ORDER BY user_id FOR UPDATE""", (owner, r["renter"])).fetchall()
    deadline = min((x for x in (r["stop_at"], r["ends"]) if x), default=None)
    reason = "scheduled" if deadline and deadline <= now else ("manual" if manual else None)
    end = min(now, deadline) if deadline else now
    rid = r["id"]
    while r["funded_until"] and (r["funded_until"] < end or
            (r["funded_until"] == end and not reason)):
        if not fund_hour(c, r):
            end = r["funded_until"]
            reason = "insufficient_balance"
            break
    if not reason:
        return False
    if end <= r["starts"]:
        # A legacy lease with no prepaid time and no funds has no billable usage.
        c.execute("""UPDATE rentals SET state='cancelled',stop_reason=%s WHERE id=%s""", (reason, rid))
        return True
    seconds = Decimal(str((end-r["starts"]).total_seconds()))
    amount = (r["rate"] * seconds / 3600).quantize(CENT, rounding=ROUND_HALF_UP)
    if r["funded_until"]:
        refund = r["prepaid"] - amount
        if refund < 0:
            raise ValueError("结算超过已付金额")
        if refund:
            post(c, r["renter"], "refund", refund, "未使用时长退款", f"refund:{rid}", rid)
    else:
        # Fixed-duration leases only exist in pre-upgrade databases.
        if post(c, r["renter"], "expense", -amount, "租用支出", f"expense:{rid}", rid) is None:
            raise ValueError("旧租约余额不足")
    post(c, owner, "income", amount, "出租收入", f"income:{rid}", rid)
    c.execute("""UPDATE rentals SET state='done',ends=%s,stop_reason=%s,
        seconds=coalesce((SELECT greatest(0,extract(epoch FROM %s::timestamptz-started))
            FROM gpu_workspaces WHERE rental=%s),seconds) WHERE id=%s""", (end, reason, end, rid, rid))
    c.execute("INSERT INTO bills(rental,amount,created) VALUES(%s,%s,%s)", (rid, amount, end))
    return True
