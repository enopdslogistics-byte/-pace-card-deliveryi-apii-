"""Create a client (e.g. a bank) and print its API key.

Usage:  python -m scripts.create_client "OneUtility Microfinance Bank"
"""
import sys

from app.database import Base, SessionLocal, engine
from app.routers.ops import create_client_record


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit('Usage: python -m scripts.create_client "Client name"')
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        client, api_key = create_client_record(db, sys.argv[1])
    print(f"Client created: {client.name} (id {client.id})")
    print(f"API key (shown once, store it safely): {api_key}")


if __name__ == "__main__":
    main()
