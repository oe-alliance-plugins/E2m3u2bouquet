"""Keeps the last messages for the log screen: print("Some text", file=log)"""
from collections import deque
import sys

_parts = deque(maxlen=1000)  # print writes the text and the end of the line, that makes about 500 lines


def write(data):
	_parts.append(data)
	sys.stdout.write(data)


def getvalue():
	return ''.join(_parts.copy())
