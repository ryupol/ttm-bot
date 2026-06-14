def resolve(config: dict, key: str, **kwargs) -> str:
    selector = config["selectors"][key]
    if kwargs:
        selector = selector.format(**kwargs)
    return selector
