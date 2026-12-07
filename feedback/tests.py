from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from django.db import IntegrityError, connection, transaction
from django.test import TestCase, TransactionTestCase
from rest_framework.test import APIClient

from accounts.models import User
from catalog.models import Category, City, Destination
from staff.models import AuditEntry

from . import services
from .models import Favorite, Review

ROOT = "/api/v1/"


def place():
    cat = Category.objects.create(city=City.objects.get_or_create(name="Đà Nẵng")[0], name="Văn hóa", slug="van-hoa", description="Di sản Việt Nam")
    return Destination.objects.create(
        name="Đình làng",
        category=cat,
        region="Đà Nẵng",
        region_slug="da-nang",
        address="Đường làng",
        description="Di tích văn hóa",
    )


class FeedbackTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.owner = User.objects.create_user("owner@example.test", full_name="Chủ sở hữu")
        self.editor = User.objects.create_user(
            "moderator@example.test", role="STAFF", permissions=["STAFF_REVIEW"]
        )
        self.other = User.objects.create_user("other@example.test")
        self.dest = place()
        self.path = ROOT + "destinations/" + self.dest.pk
        self.fav = ROOT + "favorites/" + self.dest.pk
        self.mine = ROOT + "reviews/mine"
        self.body = {"destinationId": self.dest.pk, "rating": 4, "comment": "Một địa điểm đẹp"}

    def test_favorite_privacy_and_idempotence(self):
        self.assertEqual(self.client.get(ROOT + "favorites").status_code, 401)
        self.client.force_login(self.owner)
        for _ in range(2):
            self.assertEqual(self.client.put(self.fav).json(), {"isFavorite": True})
        self.assertEqual(Favorite.objects.count(), 1)
        self.assertTrue(self.client.get(self.path).json()["destination"]["isFavorite"])
        self.client.force_login(self.other)
        self.assertFalse(self.client.get(self.path).json()["isFavorite"])
        self.assertEqual(self.client.get(ROOT + "favorites").json(), [])
        self.dest.category.status = "HIDDEN"
        self.dest.category.save()
        self.assertEqual(self.client.put(self.fav).status_code, 404)
        self.client.force_login(self.owner)
        unavailable = self.client.get(ROOT + "favorites").json()[0]
        self.assertNotIn(self.dest.name, str(unavailable))
        self.assertFalse(unavailable["effectivelyPublic"])
        for _ in range(2):
            self.assertEqual(self.client.delete(self.fav).json(), {"isFavorite": False})

    def test_revision_moderation_visibility_and_averages(self):
        self.client.force_login(self.owner)
        for extra in (
            {"status": "PUBLISHED"},
            {"rating": 0},
            {"rating": 1.5},
            {"comment": "short"},
            {"owner": str(self.other.pk)},
        ):
            self.assertEqual(
                self.client.put(self.mine, {**self.body, **extra}, format="json").status_code, 400
            )
        first = self.client.put(self.mine, self.body, format="json").json()
        review_url = ROOT + "admin/reviews/" + first["id"] + "/moderate"
        decision = {
            "status": "PUBLISHED",
            "reason": "Nội dung phù hợp",
            "expectedUpdatedAt": first["updatedAt"],
        }
        self.assertEqual(self.client.post(review_url, decision, format="json").status_code, 403)
        self.assertEqual(self.client.get(self.path).json()["publishedReviews"], [])
        edited = self.client.put(self.mine, {**self.body, "rating": 5}, format="json").json()
        self.client.force_login(self.editor)
        self.assertEqual(self.client.post(review_url, decision, format="json").status_code, 409)
        decision["expectedUpdatedAt"] = edited["updatedAt"]
        for extra in ({"rating": 1}, {"comment": "Lời của quản trị"}, {"status": "PENDING"}, {"reason": "x"}):
            self.assertEqual(
                self.client.post(review_url, {**decision, **extra}, format="json").status_code, 400
            )
        self.assertEqual(self.client.post(review_url, decision, format="json").json()["status"], "PUBLISHED")
        self.assertEqual(
            self.client.get(ROOT + "admin/reviews", {"status": "PUBLISHED", "query": "đẹp"}).json()["total"],
            1,
        )
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(self.mine).json(), [])
        second = self.client.put(self.mine, {**self.body, "rating": 2}, format="json").json()
        self.client.force_login(self.editor)
        self.client.post(
            ROOT + "admin/reviews/" + second["id"] + "/moderate",
            {**decision, "expectedUpdatedAt": second["updatedAt"]},
            format="json",
        )
        self.client.logout()
        detail = self.client.get(self.path).json()
        self.assertEqual(detail["destination"]["averageRating"], 3.5)
        self.assertEqual(detail["destination"]["publishedReviewCount"], 2)
        self.assertNotIn("moderationReason", detail["publishedReviews"][0])
        self.client.force_login(self.owner)
        self.assertEqual(self.client.put(self.mine, self.body, format="json").json()["status"], "PENDING")
        self.assertEqual(self.client.get(self.path).json()["destination"]["averageRating"], 2)
        self.client.force_login(self.editor)
        second_url = ROOT + "admin/reviews/" + second["id"] + "/moderate"
        published = self.client.get(ROOT + "admin/reviews", {"status": "PUBLISHED"}).json()["items"][0]
        hidden = self.client.post(
            second_url,
            {"status": "HIDDEN", "expectedUpdatedAt": published["updatedAt"], "reason": "Tạm ẩn để kiểm tra"},
            format="json",
        )
        self.assertEqual(hidden.json()["status"], "HIDDEN")
        public = self.client.get(self.path).json()
        self.assertIsNone(public["destination"]["averageRating"])
        self.assertEqual(public["publishedReviews"], [])
        self.assertEqual(AuditEntry.objects.filter(target_type="REVIEW").count(), 3)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Review.objects.update(rating=6)


class ConcurrentFeedback(TransactionTestCase):
    def test_parallel_add_and_upsert(self):
        owner = User.objects.create_user("race@example.test")
        dest = place()
        barrier = Barrier(2)

        def run():
            try:
                barrier.wait(timeout=10)
                services.add_favorite(owner, dest.pk)
                services.upsert(owner, {"destinationId": dest.pk, "rating": 3, "comment": "Địa điểm thú vị"})
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            tasks = [pool.submit(run) for _ in range(2)]
            for task in tasks:
                task.result(timeout=15)
        self.assertEqual((Favorite.objects.count(), Review.objects.count()), (1, 1))

    def test_edit_and_moderation_cannot_publish_unseen_text(self):
        from datetime import datetime

        from accounts.errors import Problem

        owner = User.objects.create_user("edit@example.test")
        moderator = User.objects.create_user("mod@example.test", role="STAFF", permissions=["STAFF_REVIEW"])
        dest = place()
        original = {"destinationId": dest.pk, "rating": 4, "comment": "Nội dung ban đầu"}
        review = services.upsert(owner, original)
        barrier = Barrier(2)

        def writer(deciding):
            try:
                barrier.wait(timeout=10)
                if deciding:
                    services.moderate(
                        moderator,
                        review["id"],
                        {
                            "expectedUpdatedAt": datetime.fromisoformat(review["updatedAt"]),
                            "status": "PUBLISHED",
                            "reason": "Đã xem bản cũ",
                        },
                    )
                else:
                    services.upsert(owner, {**original, "comment": "Nội dung mới chưa duyệt"})
                return 200
            except Problem as error:
                return error.status_code
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            edit, decision = [pool.submit(writer, value) for value in (False, True)]
            self.assertEqual(edit.result(timeout=15), 200)
            self.assertIn(decision.result(timeout=15), (200, 409))
        row = Review.objects.get()
        self.assertEqual(
            (row.status, row.comment, row.moderated_at), ("PENDING", "Nội dung mới chưa duyệt", None)
        )
