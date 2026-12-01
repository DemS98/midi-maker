import logging


def setup_logging():
    logging.basicConfig(format="%(asctime)s %(message)s", datefmt="%H:%M:%S")

    logging.getLogger("src.agent").setLevel(logging.INFO)
    logging.getLogger("src.api").setLevel(logging.DEBUG)

def get_logger(name: str):
    return logging.getLogger(f"src.api.{name}")