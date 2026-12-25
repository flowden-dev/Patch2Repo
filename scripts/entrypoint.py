import sys

if sys.argv[1:] == ["--helper"]:
    from patch2repo.helpers import serve

    raise SystemExit(serve())

from patch2repo.app import main

raise SystemExit(main())
