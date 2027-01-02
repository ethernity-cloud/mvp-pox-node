"""What the agent reads of an order and of a DO request: the members it takes
of the PoX's answers to _getOrder and _getDORequest."""


class DORequest:
    def __init__(self, req):
        self.duration = req[5]


class Order:
    def __init__(self, req):
        self.do_req = req[2]
