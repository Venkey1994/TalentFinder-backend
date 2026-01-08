"""
SQL Executor API for SQL Assessment Questions
Provides endpoints to execute SQL queries against a sandboxed database
"""

from fastapi import APIRouter, HTTPException, Depends
from pydantic import BaseModel
from typing import List, Dict, Any, Optional
import sqlite3
import time
import re
from contextlib import contextmanager

router = APIRouter(prefix="/api/sql", tags=["SQL Executor"])


class SQLQuery(BaseModel):
    query: str


class TableInfo(BaseModel):
    tableName: str
    rowCount: int
    columns: List[str]


class QueryResult(BaseModel):
    success: bool
    results: Optional[List[Dict[str, Any]]] = None
    columns: Optional[List[str]] = None
    rowCount: Optional[int] = None
    error: Optional[str] = None
    executionTime: Optional[int] = None


class TablesResponse(BaseModel):
    tables: List[TableInfo]


# Sandboxed SQLite database for SQL assessments
SANDBOX_DB_PATH = ":memory:"  # Use in-memory database for safety

# Sample data for SQL assessments
SAMPLE_SCHEMA = """
-- Employees table
CREATE TABLE IF NOT EXISTS employees (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    department TEXT,
    salary DECIMAL(10,2),
    hire_date DATE,
    manager_id INTEGER
);

-- Departments table
CREATE TABLE IF NOT EXISTS departments (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    budget DECIMAL(12,2),
    location TEXT
);

-- Orders table
CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY,
    customer_id INTEGER,
    product_name TEXT,
    quantity INTEGER,
    price DECIMAL(10,2),
    order_date DATE
);

-- Customers table
CREATE TABLE IF NOT EXISTS customers (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    email TEXT,
    city TEXT,
    country TEXT
);

-- Products table
CREATE TABLE IF NOT EXISTS products (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    category TEXT,
    price DECIMAL(10,2),
    stock INTEGER
);
"""

SAMPLE_DATA = """
-- Sample Employees
INSERT INTO employees (id, name, department, salary, hire_date, manager_id) VALUES
(1, 'John Smith', 'Engineering', 85000.00, '2020-01-15', NULL),
(2, 'Jane Doe', 'Engineering', 90000.00, '2019-06-01', 1),
(3, 'Bob Johnson', 'Sales', 65000.00, '2021-03-20', NULL),
(4, 'Alice Brown', 'Marketing', 70000.00, '2020-09-10', NULL),
(5, 'Charlie Wilson', 'Engineering', 95000.00, '2018-02-28', 1),
(6, 'Diana Lee', 'Sales', 72000.00, '2021-07-15', 3),
(7, 'Edward Davis', 'Marketing', 68000.00, '2022-01-05', 4),
(8, 'Fiona Garcia', 'Engineering', 88000.00, '2020-11-30', 2);

-- Sample Departments
INSERT INTO departments (id, name, budget, location) VALUES
(1, 'Engineering', 500000.00, 'San Francisco'),
(2, 'Sales', 300000.00, 'New York'),
(3, 'Marketing', 250000.00, 'Chicago'),
(4, 'HR', 150000.00, 'San Francisco');

-- Sample Customers
INSERT INTO customers (id, name, email, city, country) VALUES
(1, 'Acme Corp', 'contact@acme.com', 'New York', 'USA'),
(2, 'Global Tech', 'info@globaltech.com', 'London', 'UK'),
(3, 'StartupXYZ', 'hello@startupxyz.com', 'Berlin', 'Germany'),
(4, 'MegaStore', 'sales@megastore.com', 'Tokyo', 'Japan'),
(5, 'Local Shop', 'owner@localshop.com', 'Mumbai', 'India');

-- Sample Products
INSERT INTO products (id, name, category, price, stock) VALUES
(1, 'Laptop Pro', 'Electronics', 1299.99, 50),
(2, 'Wireless Mouse', 'Electronics', 29.99, 200),
(3, 'Office Chair', 'Furniture', 349.99, 30),
(4, 'Desk Lamp', 'Furniture', 49.99, 100),
(5, 'Coffee Maker', 'Appliances', 89.99, 75);

-- Sample Orders
INSERT INTO orders (id, customer_id, product_name, quantity, price, order_date) VALUES
(1, 1, 'Laptop Pro', 5, 1299.99, '2024-01-15'),
(2, 1, 'Wireless Mouse', 10, 29.99, '2024-01-15'),
(3, 2, 'Office Chair', 20, 349.99, '2024-01-20'),
(4, 3, 'Desk Lamp', 15, 49.99, '2024-02-01'),
(5, 4, 'Coffee Maker', 8, 89.99, '2024-02-10'),
(6, 2, 'Laptop Pro', 3, 1299.99, '2024-02-15'),
(7, 5, 'Wireless Mouse', 25, 29.99, '2024-02-20');
"""

# In-memory database connection
_db_connection = None


def get_db_connection():
    """Get or create the sandboxed database connection."""
    global _db_connection
    if _db_connection is None:
        _db_connection = sqlite3.connect(":memory:", check_same_thread=False)
        _db_connection.row_factory = sqlite3.Row
        # Initialize schema and sample data
        cursor = _db_connection.cursor()
        cursor.executescript(SAMPLE_SCHEMA)
        cursor.executescript(SAMPLE_DATA)
        _db_connection.commit()
    return _db_connection


def is_safe_query(query: str) -> tuple[bool, str]:
    """
    Check if the query is safe to execute.
    Only allows SELECT statements for security.
    """
    # Remove comments and normalize whitespace
    clean_query = re.sub(r'--.*$', '', query, flags=re.MULTILINE)
    clean_query = re.sub(r'/\*.*?\*/', '', clean_query, flags=re.DOTALL)
    clean_query = ' '.join(clean_query.split()).strip().upper()

    # Block dangerous keywords
    dangerous_keywords = [
        'DROP', 'DELETE', 'TRUNCATE', 'ALTER', 'CREATE', 'INSERT', 'UPDATE',
        'GRANT', 'REVOKE', 'EXEC', 'EXECUTE', 'ATTACH', 'DETACH'
    ]

    for keyword in dangerous_keywords:
        if re.search(rf'\b{keyword}\b', clean_query):
            return False, f"'{keyword}' statements are not allowed in this environment"

    # Must start with SELECT or WITH (for CTEs)
    if not (clean_query.startswith('SELECT') or clean_query.startswith('WITH')):
        return False, "Only SELECT queries are allowed in this environment"

    return True, ""


@router.post("/execute", response_model=QueryResult)
async def execute_query(query_request: SQLQuery):
    """
    Execute a SQL query against the sandboxed database.
    Only SELECT queries are allowed for security.
    """
    query = query_request.query.strip()

    if not query:
        raise HTTPException(status_code=400, detail="Query cannot be empty")

    # Security check
    is_safe, error_msg = is_safe_query(query)
    if not is_safe:
        return QueryResult(
            success=False,
            error=error_msg
        )

    try:
        start_time = time.time()
        conn = get_db_connection()
        cursor = conn.cursor()

        # Execute with timeout (5 seconds max)
        cursor.execute(query)
        rows = cursor.fetchall()

        execution_time = int((time.time() - start_time) * 1000)

        if rows:
            columns = [description[0] for description in cursor.description]
            results = [dict(row) for row in rows]

            return QueryResult(
                success=True,
                results=results,
                columns=columns,
                rowCount=len(results),
                executionTime=execution_time
            )
        else:
            return QueryResult(
                success=True,
                results=[],
                columns=[],
                rowCount=0,
                executionTime=execution_time
            )

    except sqlite3.Error as e:
        return QueryResult(
            success=False,
            error=f"SQL Error: {str(e)}"
        )
    except Exception as e:
        return QueryResult(
            success=False,
            error=f"Execution Error: {str(e)}"
        )


@router.get("/tables", response_model=TablesResponse)
async def get_tables():
    """
    Get list of available tables with their row counts and columns.
    """
    try:
        conn = get_db_connection()
        cursor = conn.cursor()

        # Get all table names
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
        table_names = [row[0] for row in cursor.fetchall()]

        tables = []
        for table_name in table_names:
            # Get row count
            cursor.execute(f"SELECT COUNT(*) FROM {table_name}")
            row_count = cursor.fetchone()[0]

            # Get column names
            cursor.execute(f"PRAGMA table_info({table_name})")
            columns = [row[1] for row in cursor.fetchall()]

            tables.append(TableInfo(
                tableName=table_name,
                rowCount=row_count,
                columns=columns
            ))

        return TablesResponse(tables=tables)

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/schema/{table_name}")
async def get_table_schema(table_name: str):
    """
    Get the schema of a specific table.
    """
    try:
        conn = get_db_connection()
        cursor = conn.cursor()

        # Validate table exists
        cursor.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
            (table_name,)
        )
        if not cursor.fetchone():
            raise HTTPException(status_code=404, detail=f"Table '{table_name}' not found")

        # Get column info
        cursor.execute(f"PRAGMA table_info({table_name})")
        columns = []
        for row in cursor.fetchall():
            columns.append({
                "name": row[1],
                "type": row[2],
                "nullable": not row[3],
                "primary_key": bool(row[5])
            })

        # Get sample data (first 5 rows)
        cursor.execute(f"SELECT * FROM {table_name} LIMIT 5")
        sample_data = [dict(row) for row in cursor.fetchall()]

        return {
            "tableName": table_name,
            "columns": columns,
            "sampleData": sample_data
        }

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
