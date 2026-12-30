import psycopg 
import json, uuid
from pathlib import Path
from app.config import settings

from psycopg.rows import dict_row

# Data Directory
DATA = Path(__file__).resolve().parents[1]/'data'

# Connection to the database
def connect():
    if not settings.database_url:
        raise RuntimeError("Database URL is not configured")
    return psycopg.connect(settings.database_url, row_factory=dict_row)

# DB Schema Initialization
def init():
    with connect() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS orders(id TEXT PRIMARY KEY, customer TEXT, status TEXT, amount NUMERIC(12, 2), delivered BOOLEAN DEFAULT FALSE, refunded BOOLEAN DEFAULT FALSE)")
        conn.execute("CREATE TABLE IF NOT EXISTS events(id UUID PRIMARY KEY, thread_id TEXT, kind TEXT, detail JSONB, created_at TIMESTAMP DEFAULT NOW())")
        conn.execute('CREATE TABLE IF NOT EXISTS messages(id UUID PRIMARY KEY,thread_id TEXT,role TEXT,content TEXT,created_at TIMESTAMPTZ DEFAULT now())')
        conn.execute('CREATE TABLE IF NOT EXISTS refund_requests(id UUID PRIMARY KEY,thread_id TEXT NOT NULL,order_id TEXT NOT NULL,decision TEXT NOT NULL,amount NUMERIC(12,2) NOT NULL,created_at TIMESTAMPTZ DEFAULT now(),decided_at TIMESTAMPTZ)')
        conn.execute('CREATE TABLE IF NOT EXISTS cancellation_requests(id UUID PRIMARY KEY,thread_id TEXT NOT NULL,order_id TEXT NOT NULL,decision TEXT NOT NULL,created_at TIMESTAMPTZ DEFAULT now(),decided_at TIMESTAMPTZ)')
        conn.execute('CREATE TABLE IF NOT EXISTS memory_facts(thread_id TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL, updated_at TIMESTAMPTZ DEFAULT now(), PRIMARY KEY(thread_id,key))')
        conn.execute('CREATE TABLE IF NOT EXISTS knowledge_documents(id TEXT PRIMARY KEY,title TEXT,body TEXT,created_at TIMESTAMPTZ DEFAULT now())')
        for o in json.loads((DATA/'orders.json').read_text()):
            conn.execute('INSERT INTO orders(id,customer,status,amount,delivered,refunded) VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT (id) DO NOTHING',(o['id'],o['customer'],o['status'],o['amount'],o['delivered'],o['refunded']))
        for d in json.loads((DATA/'policy.json').read_text(encoding='utf-8')):
            conn.execute('INSERT INTO knowledge_documents(id,title,body) VALUES(%s,%s,%s) ON CONFLICT (id) DO NOTHING',(d['id'],d['title'],d['text']))


def event(thread, kind, detail):
    with connect() as conn:
        conn.execute('INSERT INTO events(id,thread_id,kind,detail) VALUES(%s,%s,%s,%s::jsonb)',(uuid.uuid4()),thread,kind,json.dumps(detail, default=str))

def message(thread, role, content):
    with connect() as conn:
        conn.execute('INSERT INTO messages(id,thread_id,role,content) VALUES(%s,%s,%s,%s)',(uuid.uuid4(),thread,role,content))

def history(thread, limit=12):
    with connect() as conn:
        return list(reversed(conn.execute("SELECT role, content, FROM messages WHERE thread_id=%s ORDER BY created_at DESC LIMIT %s",(thread,limit)).fetchall()))

def policies():
    with connect() as conn:
        return conn.execute("SELECT id, title, body FROM knowledge_documents ORDER BY id").fetchall()

def get_order(order_id):
    with connect() as conn:
        row = conn.execute("SELECT * FROM orders WHERE id=%s",(order_id,)).fetchone()
        if row:row['amount'] = float(row['amount'])
        return row

def refund(order_id):
    with connect() as conn:
        return conn.execute("UPDATE orders SET refunded=TRUE, status='Refunded' WHERE id=%s AND refunded=FALSE RETURNING id",(order_id,)).fetchone()

def save_fact(thread_id, key, value):
    with connect() as conn:
        conn.execute('INSERT INTO memory_facts(thread_id,key,value) VALUES(%s,%s,%s) ON CONFLICT(thread_id,key) DO UPDATE SET value=EXCLUDED.value,updated_at=now()', (thread_id,key,value))


def facts(thread_id):
    with connect() as conn:
        return {r['key']: r['value'] for r in conn.execute('SELECT key,value FROM memory_facts WHERE thread_id=%s',(thread_id,)).fetchall()}


def record_refund_request(thread_id, order_id, amount):
    with connect() as conn:
        existing=conn.execute("SELECT id FROM refund_requests WHERE thread_id=%s AND order_id=%s AND decision='pending'",(thread_id,order_id)).fetchone()
        if existing: return str(existing['id'])
        rid=uuid.uuid4()
        conn.execute('INSERT INTO refund_requests(id,thread_id,order_id,decision,amount) VALUES(%s,%s,%s,%s,%s)',(rid,thread_id,order_id,'pending',amount))
        return str(rid)


def decide_refund_request(request_id, approved):
    # Lock the request row and order row in one transaction. No duplicate approval.
    with connect() as conn:
        req=conn.execute('SELECT * FROM refund_requests WHERE id=%s FOR UPDATE',(request_id,)).fetchone()
        if not req: raise ValueError('Unknown refund request')
        if req['decision']!='pending': return req['decision']
        order=conn.execute('SELECT * FROM orders WHERE id=%s FOR UPDATE',(req['order_id'],)).fetchone()
        if not order: raise ValueError('Order not found')
        if approved and order['refunded']: outcome='already_refunded'
        elif approved and order['delivered']: outcome='needs_return_review'
        elif approved:
            conn.execute("UPDATE orders SET refunded=TRUE,status='Refund approved' WHERE id=%s",(req['order_id'],))
            outcome='approved'
        else: outcome='rejected'
        conn.execute('UPDATE refund_requests SET decision=%s,decided_at=now() WHERE id=%s',(outcome,request_id))
        return outcome


def record_cancellation_request(thread_id, order_id):
    """Record a cancellation request without changing the order automatically."""
    with connect() as conn:
        order = conn.execute('SELECT id FROM orders WHERE id=%s', (order_id,)).fetchone()
        if not order:
            raise ValueError('Order not found')
        existing = conn.execute(
            "SELECT id FROM cancellation_requests WHERE thread_id=%s AND order_id=%s AND decision='pending'",
            (thread_id, order_id),
        ).fetchone()
        if existing:
            return str(existing['id'])
        request_id = uuid.uuid4()
        conn.execute(
            'INSERT INTO cancellation_requests(id,thread_id,order_id,decision) VALUES(%s,%s,%s,%s)',
            (request_id, thread_id, order_id, 'pending'),
        )
        return str(request_id)


def decide_cancellation_request(request_id, approved):
    """Apply an approved cancellation only while the order is still Processing."""
    with connect() as conn:
        request = conn.execute(
            'SELECT * FROM cancellation_requests WHERE id=%s FOR UPDATE', (request_id,)
        ).fetchone()
        if not request:
            raise ValueError('Unknown cancellation request')
        if request['decision'] != 'pending':
            return request['decision']

        order = conn.execute(
            'SELECT * FROM orders WHERE id=%s FOR UPDATE', (request['order_id'],)
        ).fetchone()
        if not order:
            raise ValueError('Order not found')

        if not approved:
            outcome = 'rejected'
        elif order['status'] == 'Cancelled':
            outcome = 'already_cancelled'
        elif order['status'] == 'Processing':
            conn.execute(
                "UPDATE orders SET status='Cancelled' WHERE id=%s", (request['order_id'],)
            )
            outcome = 'approved'
        else:
            outcome = 'needs_return_review'

        conn.execute(
            'UPDATE cancellation_requests SET decision=%s,decided_at=now() WHERE id=%s',
            (outcome, request_id),
        )
        return outcome
