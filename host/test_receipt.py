import unittest

from receipt import send_receipt


class Receipts(unittest.TestCase):
    def setUp(self):
        self.issue = {'number': 17, 'comments': 0}
        self.comments = []
        self.writes = 0
        self.marker = '<!-- synthetic:request:17 -->'
        self.body = self.marker + '\nfixture finished'

    def api(self, n, suffix, body=None):
        self.assertEqual(n, self.issue['number'])
        if body is None:
            self.assertEqual(suffix, '/comments?per_page=100')
            return self.comments[:100]
        self.assertEqual(suffix, '/comments')
        self.writes += 1
        self.comments.append({'user': {'id': 71}, 'body': body})
        self.issue['comments'] = len(self.comments)
        return self.comments[-1]

    def send(self, api=None):
        return send_receipt(self.issue, self.marker, self.body, 71, api or self.api)

    def test_ambiguous_response_no_duplicate(self):
        def lost(*args):
            result = self.api(*args)
            if len(args) == 3:
                raise TimeoutError()
            return result
        with self.assertRaises(TimeoutError):
            self.send(lost)
        self.assertEqual(self.send(), 'already_sent')
        self.assertEqual(self.writes, 1)

    def test_same_marker_different_body_keeps_original(self):
        self.assertEqual(self.send(), 'sent')
        self.body += ' changed'
        with self.assertRaisesRegex(ValueError, 'RESULT_CONFLICT'):
            self.send()
        self.assertEqual(self.writes, 1)

    def test_other_author_is_not_the_receipt(self):
        self.comments.append({'user': {'id': 22}, 'body': self.body})
        self.issue['comments'] = 1
        self.assertEqual(self.send(), 'sent')
        self.assertEqual(self.send(), 'already_sent')
        self.assertEqual(self.writes, 1)

    def test_incomplete_readback_does_not_post(self):
        self.comments.extend([{'user': {'id': 22}, 'body': 'note'}] * 101)
        self.issue['comments'] = len(self.comments)
        with self.assertRaisesRegex(ValueError, 'CHECK_COMMENTS'):
            self.send()
        self.assertEqual(self.writes, 0)

    def test_unconfirmed_author_or_body_is_not_success(self):
        for echoed in ({'user': {'id': 22}, 'body': self.body},
                       {'user': {'id': 71}, 'body': 'different'}):
            with self.subTest(echoed=echoed), self.assertRaisesRegex(ValueError, 'UNCONFIRMED'):
                self.send(lambda *_: echoed)
