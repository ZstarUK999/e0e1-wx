from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db.models import Player
from app.http.routers.players import list_players


def test_player_pages_are_bounded_and_newest_first():
    engine = create_engine("sqlite://")
    Player.__table__.create(engine)
    with Session(engine) as session:
        session.add_all(Player(player_id=str(i)) for i in range(205))
        session.flush()
        pages = [list_players(session, "admin", offset, 100) for offset in (0, 100, 200, 300)]
        assert [len(page) for page in pages] == [100, 100, 5, 0]
        assert [int(row.player_id) for page in pages for row in page] == list(reversed(range(205)))
