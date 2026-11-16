"""Close selected standard descriptors only in a disposable exec child."""
import os
import sys

if __name__ == '__main__':
    for fd in filter(None, sys.argv[1].split(',')):
        os.close(int(fd))
    os.execvp(sys.argv[2], sys.argv[2:])
