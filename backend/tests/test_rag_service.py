import unittest
from app.services import rag_service


class TestRagService(unittest.TestCase):
    def test_rag_knowledge_loaded(self):
        docs, df, avg_len = rag_service._index()
        self.assertGreater(len(docs), 0)
        self.assertGreater(avg_len, 0)
        # Check that newly added knowledge files are present
        titles = {d.title for d in docs}
        self.assertIn("Broadleaf Weed Identification Manual", titles)
        matches = [t for t in titles if "grassy" in t.lower() or "grasses" in t.lower()]
        self.assertTrue(len(matches) > 0)

    def test_rag_broadleaf_weed_search(self):
        results = rag_service.search("marestail horseweed rosette", k=3)
        self.assertGreater(len(results), 0)
        top_hit = results[0]
        self.assertTrue("horseweed" in top_hit.section.lower() or "marestail" in top_hit.text.lower())

    def test_rag_grassy_weed_search(self):
        results = rag_service.search("barnyardgrass panicle purple ligule absent", k=3)
        self.assertGreater(len(results), 0)
        found = any("barnyardgrass" in r.section.lower() or "barnyardgrass" in r.text.lower() for r in results)
        self.assertTrue(found)

    def test_rag_sedges_search(self):
        results = rag_service.search("yellow nutsedge tuber rhizome", k=3)
        self.assertGreater(len(results), 0)
        found = any("nutsedge" in r.text.lower() for r in results)
        self.assertTrue(found)

    def test_soybean_weed_knowledge_loaded(self):
        docs, _, _ = rag_service._index()
        titles = {d.title for d in docs}
        for t in ("Soybean Broadleaf Weed Profiles", "Soybean Grass and Sedge Weed Profiles",
                  "Soybean Herbicide Groups and Trait Systems", "Herbicide Resistance in the Field",
                  "Weed Competition and Control Timing in Soybeans", "Drone Weed Scouting Through the Season",
                  "Weed Identification Glossary"):
            self.assertIn(t, titles)

    def test_farmer_questions_find_soybean_answers(self):
        cases = {
            "how do I tell palmer amaranth from waterhemp": "Telling Palmer amaranth, waterhemp",
            "what is a ligule": "Ligule",
            "my neighbor sprayed dicamba and my beans are cupped": "drift injury",
            "preemergence herbicide for soybean": "Preemergence herbicides for soybeans",
            "giant ragweed taller than soybean canopy": "Giant ragweed",
        }
        for question, section in cases.items():
            top = rag_service.search(question, k=5)[0]
            self.assertIn(section, top.section, question)

    def test_turf_product_lists_carry_the_soybean_warning(self):
        """The University of Tennessee turf manual's product lists stay in the
        knowledge base, but every passage of them must say they are not for soybeans."""
        docs, _, _ = rag_service._index()
        for d in docs:
            if "Bensumec" in d.text or "Trimec" in d.text:
                self.assertIn("not labeled for soybeans", d.text, d.section)


if __name__ == "__main__":
    unittest.main()
