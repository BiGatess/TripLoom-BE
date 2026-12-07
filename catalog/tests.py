from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

from django.db import IntegrityError, close_old_connections, connection, transaction
from django.db.models.deletion import ProtectedError
from django.test import TestCase, TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.errors import Problem
from accounts.models import User
from staff.models import AuditEntry
from . import queries, services
from .models import Category, City, Destination, ServiceReservation, TravelService


ROOT = "/api/v1/"
CATEGORY = {"city": "Đà Nẵng", "name": "Di sản", "description": "Danh mục di sản", "status": "ACTIVE"}
DEST = {"name": "Đình làng", "region": "Đà Nẵng", "address": "Số 25 phố cổ", "description": "Di tích trong làng",
        "estimatedCostVnd": None, "openingHours": "", "imageUrl": "/images/dinh.svg", "galleryUrls": [], "status": "ACTIVE"}
SERVICE = {"name": "Tour đi bộ", "description": "Đi bộ thăm làng cổ", "serviceType": "Tour",
           "pricePerGuestVnd": 100000, "maxDailyCapacity": 10, "imageUrl": "", "status": "ACTIVE"}


class CatalogTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        City.objects.create(name=CATEGORY["city"])
        cls.admin = User.objects.create_user("admin@example.test", role="ADMIN")
        cls.editor = User.objects.create_user("editor@example.test", role="STAFF", permissions=["STAFF_DESTINATION"])
        cls.operator = User.objects.create_user("service@example.test", role="STAFF", permissions=["STAFF_SERVICE"])
        cls.member = User.objects.create_user("visitor@example.test")

    def setUp(self):
        self.client = APIClient(enforce_csrf_checks=True)
        self.client.force_login(self.admin)
        self.client.get(ROOT + "auth/session")

    def send(self, path, data, method="post", status=201):
        response = getattr(self.client, method)(ROOT + path, data, format="json",
                        HTTP_X_CSRFTOKEN=self.client.cookies["csrftoken"].value)
        self.assertEqual(response.status_code, status, (path, response.content[:300]))
        return response.json()

    def chain(self):
        category = self.send("admin/categories", CATEGORY)
        dest = self.send("admin/destinations", dict(DEST, categoryId=category["id"]))
        service = self.send("admin/services", dict(SERVICE, destinationId=dest["id"]))
        return category, dest, service

    def test_updates_status_conflicts_and_audit(self):
        cat, dest, svc = self.chain()
        self.assertIsNone(dest["estimatedCostVnd"])
        self.assertEqual(svc["imageUrl"], DEST["imageUrl"])
        for group, row, data in [("destinations", dest, dict(DEST, categoryId=cat["id"], estimatedCostVnd=0)),
                                  ("services", svc, dict(SERVICE, destinationId=dest["id"], pricePerGuestVnd=0))]:
            path = f"admin/{group}/{row['id']}"
            self.send(path, data, "put", 400)
            changed = self.send(path, dict(data, expectedVersion=1), "put", 200)
            self.assertEqual(changed["version"], 2)
            self.send(path, dict(data, expectedVersion=1), "put", 409)
            self.send(path+"/status", {"status":"HIDDEN","expectedVersion":1}, "patch", 409)
            self.send(path+"/status", {"status":"HIDDEN","expectedVersion":2}, "patch", 200)
            self.assertEqual(self.client.get(ROOT + group + "/" + row["id"]).status_code, 404)
            self.send(path+"/status", {"status":"ACTIVE","expectedVersion":3}, "patch", 200)
            self.assertEqual(self.client.delete(ROOT+path, HTTP_X_CSRFTOKEN=self.client.cookies["csrftoken"].value).status_code,405)
        self.assertEqual(Destination.objects.get().estimated_cost_vnd, 0)
        self.assertEqual(TravelService.objects.get().price_per_guest_vnd, 0)
        renamed = self.send("admin/categories/"+cat["id"], dict(CATEGORY, name="Di tích"), "put", 200)
        self.assertEqual(renamed["slug"], cat["slug"])
        audit = self.client.get(ROOT+"admin/audit-logs", {"target_type":"CATALOG"}).json()
        self.assertEqual(audit["total"], 10)
        self.assertTrue(all(entry["actorId"] == str(self.admin.pk) for entry in audit["items"]))
        self.assertNotIn(DEST["imageUrl"], str(audit))

    def test_hidden_chains_permissions_and_history(self):
        cat, dest, svc = self.chain()
        day = timezone.localdate()
        booking = ServiceReservation.objects.create(service_id=svc["id"], service_date=day, guest_count=2, status="CONFIRMED")
        self.send("admin/categories/"+cat["id"], dict(CATEGORY,status="HIDDEN"), "put", 200)
        for user, denied in [(None,401), (self.member,403), (self.editor,403), (self.operator,403)]:
            self.client.logout()
            if user:
                self.client.force_login(user)
            self.client.get(ROOT+"auth/session")
            for group, row in [("categories",cat),("destinations",dest),("services",svc)]:
                privileged = (group == "destinations" and user == self.editor) or (group == "services" and user == self.operator)
                self.assertEqual(self.client.get(ROOT+group).json()["total"],0)
                response = self.client.get(ROOT+group,{"include_hidden":"true"})
                self.assertEqual(response.status_code,200 if privileged else denied)
                if privileged:
                    self.assertEqual(response.json()["items"][0]["id"],row["id"])
                if group != "categories":
                    self.assertEqual(self.client.get(ROOT+group+"/"+row["id"]).status_code,404)
                    detail = self.client.get(ROOT+group+"/"+row["id"],{"include_hidden":"true"})
                    self.assertEqual(detail.status_code,200 if privileged else denied)
                    if privileged and group == "destinations":
                        self.assertEqual(detail.json()["services"],[])
                if not privileged:
                    self.send("admin/"+group,{},status=denied)
            self.assertEqual(self.client.get(ROOT+"services/"+svc["id"]+"/availability",{"service_date":day}).status_code,404)
        self.client.force_login(self.editor)
        self.send("admin/destinations",dict(DEST,categoryId=cat["id"]),status=400)
        self.send("admin/destinations/"+dest["id"],dict(DEST,categoryId=cat["id"],expectedVersion=1),"put",200)
        self.client.force_login(self.operator)
        self.send("admin/services",dict(SERVICE,destinationId=dest["id"]),status=400)
        self.send("admin/services/"+svc["id"],dict(SERVICE,destinationId=dest["id"],expectedVersion=1),"put",200)
        with self.assertRaises(ProtectedError):
            TravelService.objects.get().delete()
        self.client.force_login(self.admin)
        self.send("admin/categories/"+cat["id"],CATEGORY,"put",200)
        self.assertTrue(ServiceReservation.objects.filter(pk=booking.pk).exists())
        self.assertEqual(self.client.get(ROOT+"services/"+svc["id"]+"/availability",{"service_date":day}).json()["bookedGuests"],2)

    def test_module_editors_and_related_service_visibility(self):
        cat = self.send("admin/categories", CATEGORY)
        self.client.force_login(self.editor)
        dest = self.send("admin/destinations", dict(DEST, categoryId=cat["id"]))
        self.client.force_login(self.operator)
        svc = self.send("admin/services", dict(SERVICE, destinationId=dest["id"], status="HIDDEN"))
        self.send("admin/destinations/" + dest["id"] + "/status", {"status": "HIDDEN"}, "patch", 403)
        self.client.force_login(self.editor)
        self.send("admin/services/" + svc["id"] + "/status", {"status": "ACTIVE"}, "patch", 403)
        detail = self.client.get(ROOT + "destinations/" + dest["id"], {"include_hidden": "true"}).json()
        self.assertEqual(detail["services"], [])
        self.client.force_login(self.admin)
        detail = self.client.get(ROOT + "destinations/" + dest["id"], {"include_hidden": "true"}).json()
        self.assertEqual([r["id"] for r in detail["services"]], [svc["id"]])
        self.assertEqual(self.client.get(ROOT + "destinations/" + dest["id"]).json()["services"], [])
        self.assertEqual(self.client.get(ROOT + "services/" + svc["id"] + "/availability",
                                        {"include_hidden": "true", "service_date": timezone.localdate()}).status_code, 400)

    def test_search_pagination_and_scoped_counts(self):
        cat, dest, svc = self.chain()
        for name,status in [("Đình A","ACTIVE"),("Đình B","HIDDEN")]:
            self.send("admin/destinations",dict(DEST,categoryId=cat["id"],name=name,status=status))
        self.assertEqual(self.client.get(ROOT+"categories",{"query":"di sản"}).json()["items"][0]["destinationCount"],2)
        self.assertEqual(self.client.get(ROOT+"categories",{"include_hidden":"true"}).json()["items"][0]["destinationCount"],3)
        params = {"query":"đình","category_id":cat["slug"],"region":"da-nang","page_size":1}
        first = self.client.get(ROOT+"destinations",params).json()
        second = self.client.get(ROOT+"destinations",{**params,"page":2}).json()
        self.assertEqual((first["total"],first["totalPages"],first["pageSize"],second["page"]),(2,2,1,2))
        self.assertNotEqual(first["items"][0]["id"],second["items"][0]["id"])
        result = self.client.get(ROOT+"services",{"destination_id":dest["id"],"query":"làng"}).json()
        self.assertEqual(result["items"][0]["id"],svc["id"])
        with self.assertNumQueries(2):
            queries.list_destinations({"page":1,"page_size":100,"query":"","category_id":"ALL","region":"ALL","status":"ALL"},True)
        for query in ({"page":0},{"page_size":101},{"status":"NO"},{"include_hidden":"invalid"}):
            self.assertEqual(self.client.get(ROOT+"destinations",query).status_code,400)

    def test_validation_csrf_and_constraints(self):
        self.assertEqual(self.client.post(ROOT+"admin/categories",CATEGORY,format="json").status_code,403)
        cat, dest, svc = self.chain()
        self.send("admin/categories",dict(CATEGORY,name=CATEGORY["name"].upper()),status=409)
        other=self.send("admin/categories",dict(CATEGORY,name="Di san"))
        self.assertNotEqual(other["slug"],cat["slug"])
        for changes in ({"categoryId":"missing"},{"estimatedCostVnd":-1},{"estimatedCostVnd":1.2},{"status":"X"},
                        {"imageUrl":"javascript:alert(1)"},{"imageUrl":"data:image/png;base64,QUJD"},
                        {"galleryUrls":["/images/a.jpg"]*5},{"owner":"abc"},{"region":""}):
            self.send("admin/destinations",{**DEST,"categoryId":cat["id"],**changes},status=400)
        for changes in ({"destinationId":"missing"},{"maxDailyCapacity":0},{"pricePerGuestVnd":-1},{"pricePerGuestVnd":2**53}):
            self.send("admin/services",{**SERVICE,"destinationId":dest["id"],**changes},status=400)
        with self.assertRaises(IntegrityError), transaction.atomic():
            TravelService.objects.filter(pk=svc["id"]).update(max_daily_capacity=0)
        self.assertEqual(connection.vendor,"postgresql")

    def test_city_scoping_and_category_code(self):
        self.send("admin/categories", {k:v for k,v in CATEGORY.items() if k != "city"}, status=400)
        self.send("admin/categories", dict(CATEGORY, city=" "), status=400)
        legacy = Category.objects.create(name="Trước migration", slug="truoc-migration", description="Danh mục cũ")
        linked = self.send("admin/categories/"+legacy.pk, dict(CATEGORY, name=legacy.name), "put", 200)
        self.assertEqual(linked["id"], legacy.pk)
        self.assertEqual(linked["city"], CATEGORY["city"])
        first = self.send("admin/categories", CATEGORY)
        second = self.send("admin/categories", dict(CATEGORY, city="Huế"))
        self.send("admin/cities", {"name":"HUẾ"}, status=409)
        self.assertRegex(first["code"], r"^CAT-\d{4,}$")
        self.assertNotEqual(first["code"], second["code"])
        self.send("admin/destinations", dict(DEST, categoryId=second["id"]), status=400)
        self.send("admin/destinations", dict(DEST, categoryId=first["id"]))
        self.send("admin/categories/"+first["id"], dict(CATEGORY, city="Huế"), "put", 409)
        for filters in ({"city":"Huế"}, {"query":second["code"]}, {"query":"Huế"}):
            self.assertEqual([c["id"] for c in self.client.get(ROOT+"categories", filters).json()["items"]], [second["id"]])
        reused = self.send("admin/categories", dict(CATEGORY, city="  huế  ", name="Bảo tàng"))
        self.assertEqual(reused["city"], second["city"])
        self.send("admin/categories/"+first["id"], dict(CATEGORY, city="Hải Phòng"), "put", 409)
        self.assertFalse(City.objects.filter(pk="Hải Phòng").exists())
        self.client.force_login(self.editor)
        self.send("admin/cities", {"name":"Hà Nội"}, status=403)

    def test_uploaded_images(self):
        import base64
        from io import BytesIO
        from PIL import Image

        def upload(mime, raw):
            return "data:" + mime + ";base64," + base64.b64encode(raw).decode("ascii")

        cat = self.send("admin/categories", CATEGORY)
        buffer = BytesIO()
        Image.new("RGB", (2, 2)).save(buffer, format="JPEG")
        jpeg = upload("image/jpeg", buffer.getvalue())
        svg = upload("image/svg+xml", b'<svg xmlns="http://www.w3.org/2000/svg"><rect width="1" height="1"/></svg>')
        saved = self.send("admin/destinations", dict(DEST, categoryId=cat["id"], imageUrl=jpeg, galleryUrls=[svg]))
        result = self.client.get(ROOT + "destinations/" + saved["id"]).json()["destination"]
        self.assertEqual((result["imageUrl"], result["galleryUrls"]), (jpeg, [svg]))
        for invalid in [upload("image/png", buffer.getvalue()), upload("image/jpeg", buffer.getvalue()[:16]),
                        upload("image/svg+xml", b"<svg><script/></svg>")]:
            self.send("admin/destinations", dict(DEST, categoryId=cat["id"], imageUrl=invalid), status=400)

    def test_availability_by_day_expiry_and_capacity_reduction(self):
        _, dest, svc=self.chain()
        day=timezone.localdate()+timedelta(days=1)
        for status,guests,expiry,offset in [("CONFIRMED",3,None,0),("PENDING_PAYMENT",2,60,0),("PENDING_PAYMENT",4,-1,0),
                ("EXPIRED",4,None,0),("CANCELLED",2,None,0),("CONFIRMED",9,None,1)]:
            ServiceReservation.objects.create(service_id=svc["id"],service_date=day+timedelta(days=offset),guest_count=guests,
                status=status, expires_at=timezone.now()+timedelta(minutes=expiry) if expiry else None)
        path=ROOT+"services/"+svc["id"]+"/availability"
        data=self.client.get(path,{"service_date":day}).json()
        self.assertEqual((data["bookedGuests"],data["remainingCapacity"],data["available"],data["pricePerGuestVnd"]),(5,5,True,100000))
        self.assertFalse(self.client.get(path,{"service_date":day-timedelta(days=2)}).json()["available"])
        self.assertEqual(self.client.get(path,{"service_date":"bad"}).status_code,400)
        self.send("admin/services/"+svc["id"],dict(SERVICE,destinationId=dest["id"],maxDailyCapacity=8,expectedVersion=1),"put",409)
        self.assertEqual(TravelService.objects.get().version,1)
        self.send("admin/services/"+svc["id"],dict(SERVICE,destinationId=dest["id"],maxDailyCapacity=9,expectedVersion=1),"put",200)
        self.assertFalse(self.client.get(path,{"service_date":day+timedelta(days=1)}).json()["available"])


class ConcurrentVersions(TransactionTestCase):
    def test_two_editors_same_version(self):
        admin = User.objects.create_user("race@example.test",role="ADMIN")
        category = Category.objects.create(name="Di sản",slug="di-san",description="Di sản")
        dest = Destination.objects.create(category=category,region="Huế",region_slug="hue",name="Đình làng",address="Địa chỉ",description="Di sản")
        barrier = Barrier(2)
        def edit():
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                services.save_listing(admin,Destination,{"status":"HIDDEN","expectedVersion":1},dest.pk,status_only=True)
                return 200
            except Problem as error:
                return error.status_code
            finally:
                connection.close()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=[pool.submit(edit) for _ in range(2)]
            self.assertEqual(sorted(f.result(timeout=15) for f in results),[200,409])
        self.assertEqual(AuditEntry.objects.count(),1)
