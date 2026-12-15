"""Bounded latest-only local recall. Never runs SQLite on audio/UI callbacks."""
import threading

class RecallWorker:
    def __init__(self, retrieve):
        self.retrieve=retrieve;self.condition=threading.Condition();self.pending=None
        self.closed=False;self.serial=0;self.completed=0;self.error='';self.thread=None

    def submit(self, query, valid, deliver):
        with self.condition:
            if self.closed:return
            self.serial+=1
            self.pending=(self.serial,query[:2000],valid,deliver)
            if self.thread is None:
                self.thread=threading.Thread(target=self.run,daemon=True,name='BrianaRecall');self.thread.start()
            self.condition.notify()

    def run(self):
        while True:
            with self.condition:
                self.condition.wait_for(lambda:self.closed or self.pending is not None)
                if self.closed:return
                serial,query,valid,deliver=self.pending;self.pending=None
            try:
                if not valid():continue
                result=self.retrieve(query)
                with self.condition:
                    if self.closed or serial!=self.serial or not valid():continue
                    deliver(result);self.completed+=1;self.error=''
            except Exception as exc:
                self.error=type(exc).__name__  # no query or private text in diagnostics

    def close(self):
        with self.condition:
            self.closed=True;self.pending=None;self.serial+=1;self.condition.notify_all()
