import sqlite3
import os

DB_PATH = "/data/inventory.db"

def read_default_prompt(file_path):
    """Load a prompt file. /data/prompts/ (Docker volume) is checked first."""
    filename = os.path.basename(file_path)
    paths_to_try = [
        os.path.join("/data/prompts", filename),                             # Docker volume
        file_path,                                                            # relative (local dev)
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", file_path),  # relative to src/
    ]
    for path in paths_to_try:
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    return f.read()
            except Exception as e:
                print(f"Error reading prompt file {path}: {e}")
    print(f"Warning: Could not find prompt file: {file_path}")
    return ""

def init_db():
    """
    Creates the sqlite inventory table and seeds it with mock rows.
    """
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    
    # Create the inventory table with unit_cost and model_year
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS inventory (
        sku TEXT PRIMARY KEY,
        product_name TEXT,
        current_stock INTEGER,
        reorder_point INTEGER,
        supplier_id TEXT,
        unit_cost REAL,
        model_year INTEGER
    );
    """)
    
    # Create the purchase_orders table
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS purchase_orders (
        order_id TEXT PRIMARY KEY,
        po_text TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );
    """)
    
    # Create the agent_prompts table
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS agent_prompts (
        agent_id TEXT PRIMARY KEY,
        prompt_text TEXT
    );
    """)
    
    # Seed mock data only if inventory table is empty
    cursor.execute("SELECT COUNT(*) FROM inventory")
    if cursor.fetchone()[0] == 0:
        mock_rows = [
            ("APP-01", "Wireless Earbuds", 4, 10, "SUPP-A", 45.0, 2025),
            ("APP-02", "iPhone Case", 25, 10, "SUPP-B", 15.0, 2026),
            ("APP-03", "MagSafe Charger", 2, 8, "SUPP-A", 25.0, 2024),
            ("APP-04", "Bluetooth Speaker", 15, 8, "SUPP-B", 55.0, 2022),
            ("APP-05", "Smart Watch", 3, 12, "SUPP-A", 120.0, 2025),
            ("APP-06", "USB-C Cable", 50, 15, "SUPP-C", 8.0, 2026),
            ("APP-07", "Power Bank", 6, 20, "SUPP-C", 35.0, 2023),
            ("APP-08", "Wireless Mouse", 9, 8, "SUPP-B", 20.0, 2024)
        ]
        for row in mock_rows:
            cursor.execute("""
            INSERT INTO inventory (sku, product_name, current_stock, reorder_point, supplier_id, unit_cost, model_year)
            VALUES (?, ?, ?, ?, ?, ?, ?);
            """, row)
        print("Database seeded with mock items.")
    else:
        print("Database already contains data. Seeding skipped.")
        
    # Ensure each constraint row exists and is non-empty (reseed if blank from a prior bad run)
    for agent_id, file_path in [
        ("inventory_constraints", "data/prompts/inventory_constraints_default.txt"),
        ("procurement_constraints", "data/prompts/procurement_constraints_default.txt"),
    ]:
        cursor.execute("SELECT prompt_text FROM agent_prompts WHERE agent_id = ?", (agent_id,))
        row = cursor.fetchone()
        if not row or not (row[0] or "").strip():
            default_text = read_default_prompt(file_path)
            cursor.execute(
                "INSERT OR REPLACE INTO agent_prompts (agent_id, prompt_text) VALUES (?, ?)",
                (agent_id, default_text)
            )
            print(f"Seeded default constraints for '{agent_id}'")
        
    conn.commit()
    conn.close()
    print(f"Database initialized successfully at: {DB_PATH}")

if __name__ == "__main__":
    init_db()
