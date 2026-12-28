from django.contrib.admin.models import LogEntry
from django.contrib.auth.models import Permission
from django.test import Client, TestCase
from django.urls import reverse

from accounts.admin import admin_site
from accounts.models import Student, User
from bank.models import Asset, Task, TaskAsset, Topic
from bank.tests.test_models import create_task, create_teacher


class TopicAdminTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_user("editor", role=User.Role.ADMIN, is_staff=True)
        cls.permissions = Permission.objects.filter(
            content_type__app_label="bank", content_type__model="topic",
            codename__in=["view_topic", "add_topic", "change_topic", "delete_topic"],
        )
        cls.admin.user_permissions.set(cls.permissions)
        cls.teacher = create_teacher()
        cls.topic = Topic.objects.create(name="Геометрия")
        cls.list_url = reverse("admin:bank_topic_changelist")
        cls.add_url = reverse("admin:bank_topic_add")
        cls.change_url = reverse("admin:bank_topic_change", args=[cls.topic.pk])
        cls.delete_url = reverse("admin:bank_topic_delete", args=[cls.topic.pk])

    def setUp(self):
        self.client.force_login(self.admin)

    def test_staff_with_only_topic_permissions_can_manage_topics(self):
        self.assertFalse(self.admin.is_superuser)
        self.assertContains(self.client.get(self.list_url), self.topic.name)
        self.assertNotContains(self.client.get(self.change_url), "/admin/r/")
        self.assertRedirects(self.client.post(self.add_url, {"name": "  Алгебра  "}), self.list_url)
        self.assertTrue(Topic.objects.filter(name="Алгебра").exists())
        self.assertRedirects(self.client.post(self.change_url, {"name": " Планиметрия "}), self.list_url)
        self.topic.refresh_from_db()
        self.assertEqual(self.topic.name, "Планиметрия")
        self.assertContains(self.client.get(self.delete_url), 'name="post"')
        self.assertTrue(Topic.objects.filter(pk=self.topic.pk).exists())
        self.assertRedirects(self.client.post(self.delete_url, {"post": "yes"}), self.list_url)
        self.assertFalse(Topic.objects.filter(pk=self.topic.pk).exists())

    def test_invalid_names_leave_topics_unchanged(self):
        for name in ("  ", f" {self.topic.name} "):
            with self.subTest(name=name):
                response = self.client.post(self.add_url, {"name": name})
                self.assertEqual(response.status_code, 200)
                self.assertIn("name", response.context["adminform"].form.errors)
        self.assertEqual(Topic.objects.count(), 1)

    def test_staff_needs_model_permissions_even_on_direct_urls(self):
        self.admin.user_permissions.clear()
        self.assertEqual(self.client.get(self.list_url).status_code, 403)
        self.admin.user_permissions.add(self.permissions.get(codename="view_topic"))
        self.assertContains(self.client.get(self.list_url), self.topic.name)
        for url in (self.add_url, self.change_url, self.delete_url):
            with self.subTest(url=url):
                response = self.client.post(url, {"name": "Замена", "post": "yes"})
                self.assertEqual(response.status_code, 403)
        self.assertEqual(Topic.objects.get().name, self.topic.name)

    def test_role_activity_and_restricted_session(self):
        student = User.objects.create_user("student", role=User.Role.STUDENT)
        Student.objects.create(user=student, teacher=self.teacher, initial="А", grade=9)
        for actor in (self.teacher, student, self.admin):
            with self.subTest(actor=actor.username):
                if actor == self.admin:
                    actor.is_active = False
                    actor.save(update_fields=["is_active"])
                self.client.force_login(actor)
                for response in (
                    self.client.get(self.list_url),
                    self.client.post(self.delete_url, {"post": "yes"}),
                ):
                    self.assertEqual(response.status_code, 302)
                    self.assertTrue(response.url.startswith(reverse("admin:login")))
        student.must_change = True
        student.save(update_fields=["must_change"])
        self.client.force_login(student)
        self.assertRedirects(
            self.client.get(self.list_url), reverse("accounts:change_password"),
            fetch_redirect_response=False,
        )
        self.assertEqual(self.client.post(self.delete_url, {"post": "yes"}).status_code, 403)
        self.assertTrue(Topic.objects.filter(pk=self.topic.pk).exists())

    def test_staff_with_pending_password_change_cannot_access_topics(self):
        self.admin.must_change = True
        self.admin.save(update_fields=["must_change"])
        self.assertEqual(self.client.get(self.list_url).status_code, 302)
        self.assertEqual(self.client.post(self.change_url, {"name": "Замена"}).status_code, 302)
        self.assertEqual(Topic.objects.get().name, self.topic.name)

    def test_used_topic_is_protected_without_disclosing_tasks(self):
        personal = create_task(self.topic, self.teacher, source="Личный материал")
        for actor in (self.admin, User.objects.create_superuser("setup")):
            with self.subTest(actor=actor.username):
                self.client.force_login(actor)
                for response in (
                    self.client.get(self.delete_url),
                    self.client.post(self.delete_url, {"post": "yes"}),
                ):
                    self.assertContains(response, "Тема используется в заданиях")
                    self.assertNotContains(response, 'name="post"')
                    self.assertNotContains(response, str(personal))
                    self.assertNotContains(response, personal.source)
                    self.assertNotContains(response, self.teacher.username)
                    self.assertEqual(response.context["deleted_objects"], [])
        self.assertFalse(LogEntry.objects.exists())
        self.assertEqual(Task.objects.get().topic_id, self.topic.pk)
        create_task(self.topic, self.admin)
        self.assertContains(self.client.post(self.delete_url, {"post": "yes"}), "Тема используется")
        self.assertEqual(Task.objects.filter(topic=self.topic).count(), 2)

    def test_no_reverse_lookups_or_bulk_delete(self):
        for model in (TaskAsset, Asset):
            self.assertFalse(admin_site.is_registered(model))
        task = create_task(self.topic, self.teacher)
        for lookup in ("tasks", "tasks__id", "tasks__owner_id"):
            with self.subTest(lookup=lookup):
                self.assertEqual(self.client.get(self.list_url, {lookup: task.pk}).status_code, 400)
        free = Topic.objects.create(name="Числа")
        self.client.post(self.list_url, {
            "action": "delete_selected", "_selected_action": [free.pk], "post": "yes",
        })
        self.assertTrue(Topic.objects.filter(pk=free.pk).exists())

    def test_delete_requires_confirmation_and_csrf(self):
        self.assertEqual(self.client.post(self.delete_url, {"post": "no"}).status_code, 403)
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.admin)
        self.assertEqual(client.post(self.delete_url, {"post": "yes"}).status_code, 403)
        self.assertTrue(Topic.objects.filter(pk=self.topic.pk).exists())
