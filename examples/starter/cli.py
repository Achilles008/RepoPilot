import json
import sys
from report import summarize

if __name__ == '__main__':
    print(json.dumps(summarize([int(x) for x in sys.argv[1:]])))
