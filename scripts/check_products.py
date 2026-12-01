#!/usr/bin/env python3
"""Check that a products file looks complete, using the fetcher's own rules.

Exits 0 if it does, 1 (and says why) if not. The workflow uses it before
reusing the live site's data instead of refetching.
"""

import json
import sys

from fetch_products import validate


def main(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        products, count = data["products"], data["count"]
    except (OSError, ValueError, KeyError, TypeError) as e:
        print(f"{path}: not a usable products file ({e})")
        return 1
    problems = validate(products, count)
    if len(products) != count:
        problems.append(f"count says {count} but there are {len(products)} products")
    if problems:
        print(f"{path}: " + "; ".join(problems))
        return 1
    print(f"{path}: {count} products from {data.get('generatedAt', 'unknown time')}, looks complete")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
