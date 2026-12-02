import asyncio
import unittest
from server.state_timing import StateRequestTimingMiddleware

class TimingTests(unittest.IsolatedAsyncioTestCase):
    async def request(self, app, path="/api/state", method="GET", headers=()):
        scope={"type":"http","method":method,"path":path,
               "query_string":b"password=never-log-this","headers":list(headers)}
        output=[]
        async def receive():return {"type":"http.request","body":b"","more_body":False}
        async def send(message):output.append(message)
        await app(scope,receive,send)
        return output

    async def test_correlation_and_private_data_exclusion(self):
        seen,records=[],[]
        async def endpoint(scope,receive,send):
            seen.append(scope)
            await send({"type":"http.response.start","status":200,"headers":[
                (b"content-type",b"application/json"),(b"set-cookie",b"private-cookie")]})
            await send({"type":"http.response.body","body":b'{"ready":true}'})
        backend=StateRequestTimingMiddleware(endpoint,emit=records.append)
        gateway=StateRequestTimingMiddleware(backend,stage="gateway",emit=records.append)
        rid=b"a"*32
        out=await self.request(gateway,headers=[
            (b"x-tieract-request-id",rid),(b"authorization",b"Bearer never-log-this")])
        h=dict(out[0]["headers"])
        self.assertEqual(h[b"x-tieract-request-id"],rid)
        self.assertIn(b"x-tieract-backend-ms",h);self.assertIn(b"x-tieract-gateway-ms",h)
        self.assertEqual(h[b"set-cookie"],b"private-cookie")
        self.assertEqual(out[1]["body"],b'{"ready":true}')
        self.assertEqual(len(records),2)
        self.assertEqual({r["request_id"] for r in records},{rid.decode()})
        self.assertNotIn("never-log-this",str(records));self.assertNotIn("private-cookie",str(records))
        self.assertEqual({r["outcome"] for r in records},{"complete"})

    async def test_invalid_and_duplicate_ids_are_replaced(self):
        for values in [[b"bad\r\nsecret"],[b"a"*32,b"b"*32],[b"x"*10000],[b"\xff"+b"a"*32]]:
            records=[]
            async def endpoint(scope,receive,send):
                await send({"type":"http.response.start","status":503,"headers":[]})
                await send({"type":"http.response.body","body":b"not ready"})
            out=await self.request(StateRequestTimingMiddleware(endpoint,emit=records.append),
                                   headers=[(b"x-tieract-request-id",v) for v in values])
            rid=dict(out[0]["headers"])[b"x-tieract-request-id"]
            self.assertRegex(rid.decode(),r"^[0-9a-f]{32}$")
            self.assertEqual(records[0]["status"],503);self.assertNotIn("secret",str(records))

    async def test_other_requests_are_untouched(self):
        for path,method in [("/api/stream","GET"),("/api/state","POST"),("/api/command","POST")]:
            records=[]
            async def endpoint(scope,receive,send):
                self.assertEqual(scope["headers"],[])
                await send({"type":"http.response.start","status":200,"headers":[]})
                await send({"type":"http.response.body","body":b"unchanged"})
            out=await self.request(StateRequestTimingMiddleware(endpoint,emit=records.append),path,method)
            self.assertEqual(out[0]["headers"],[]);self.assertEqual(records,[])

    async def test_cancellation_and_errors_keep_original_semantics(self):
        for error,outcome in [(asyncio.CancelledError(),"cancelled"),(RuntimeError("private detail"),"error")]:
            records=[]
            async def endpoint(scope,receive,send):raise error
            with self.assertRaises(type(error)):
                await self.request(StateRequestTimingMiddleware(endpoint,emit=records.append))
            self.assertEqual(records[0]["outcome"],outcome)
            self.assertIsNone(records[0]["status"]);self.assertNotIn("private detail",str(records))

    async def test_logging_failure_does_not_break_response(self):
        async def endpoint(scope,receive,send):
            await send({"type":"http.response.start","status":200,"headers":[]})
            await send({"type":"http.response.body","body":b"ok"})
        def broken(record):raise RuntimeError("logger unavailable")
        out=await self.request(StateRequestTimingMiddleware(endpoint,emit=broken))
        self.assertEqual(out[1]["body"],b"ok")
