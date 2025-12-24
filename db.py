from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

def make_engine(db_path: str):
    url = f"sqlite:///{db_path}"
    return create_engine(url, connect_args={"check_same_thread": False})

def make_session_factory(engine):
    return sessionmaker(bind=engine, autoflush=False, autocommit=False)
