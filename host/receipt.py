"""Post the projected receipt for an already verified original issue.

The caller supplies the authenticated API, verified issue and fixed notifier
identity. This helper neither authorizes a request nor schedules a retry.
Serialize callers per request; after an uncertain POST reconcile from the same
issue. An incomplete comment page is not evidence of absence.
"""

def require(condition, code):
    if not condition:
        raise ValueError(code)


def send_receipt(issue, marker, body, notifier_id, api):
    n = issue['number']
    if issue['comments']:
        comments = api(n, '/comments?per_page=100')
        require(len(comments) == issue['comments'], 'CHECK_COMMENTS')
        for comment in comments:
            if comment['user']['id'] == notifier_id and marker in (comment.get('body') or ''):
                require(comment['body'] == body, 'RESULT_CONFLICT')
                return 'already_sent'
    posted = api(n, '/comments', body)
    require(posted['user']['id'] == notifier_id and posted['body'] == body, 'UNCONFIRMED')
    return 'sent'
