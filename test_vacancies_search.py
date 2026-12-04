import unittest

from vacancies_search import Job, deduplicate, filter_jobs


class VacancySearchTests(unittest.TestCase):
    def setUp(self):
        self.jobs = [
            Job(
                source="test",
                title="Python Developer",
                company="Example",
                url="https://example.test/1",
                description="Remote role. English B2 required. Work from Belarus.",
                location="Worldwide",
                work_mode="remote",
            ),
            Job(
                source="test",
                title="Java Developer",
                company="Other",
                url="https://example.test/2",
                description="Onsite role. English is nice to have.",
                location="Germany",
                work_mode="office",
            ),
        ]

    def test_filters_by_keyword_and_conditions(self):
        result = filter_jobs(self.jobs, ["python"], "required", "yes", "remote")
        self.assertEqual([job.title for job in result], ["Python Developer"])

    def test_deduplicates_by_url(self):
        result = deduplicate(self.jobs + [self.jobs[0]])
        self.assertEqual(len(result), 2)


if __name__ == "__main__":
    unittest.main()

