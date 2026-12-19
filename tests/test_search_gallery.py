import os
import tempfile
import unittest
from unittest.mock import Mock, patch

import app as site


class SearchGalleryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env=patch.dict(os.environ,{'WATCHLIST_DB':self.tmp.name+'/watchlist.sqlite'})
        env.start();self.addCleanup(env.stop)
        self.client=site.app.test_client()
        site.IMPORT_JOBS.clear()

    def test_preview_has_local_images_and_cursor_without_store_checks(self):
        cards=[{'name':'Card '+str(i),'set_name':'Example','image_uris':{'normal':'https://cards.scryfall.io/normal/'+str(i)+'.jpg'}} for i in range(55)]
        cards[1].pop('image_uris')
        cards[1]['card_faces']=[{'image_uris':{'normal':'https://cards.scryfall.io/front.jpg'}}]
        response=Mock();response.json.return_value={'data':cards,'total_cards':55,'has_more':False}
        with patch.object(site.requests,'get',return_value=response),patch.object(site,'lookup_card_at_store') as store:
            first=self.client.post('/scryfall_batch',json={'query':'t:dragon'}).get_json()
            self.assertEqual(len(first['entries']),50)
            self.assertEqual(first['next_count'],5)
            self.assertTrue(all(c['image'].startswith('/watchlist/media/') for c in first['entries']))
            second=self.client.post('/scryfall_batch',json={'query':'t:dragon','cursor':first['next_cursor']}).get_json()
            self.assertEqual([c['name'] for c in second['entries']],[c['name'] for c in cards[50:]])
            self.assertEqual(second['next_count'],0)
            store.assert_not_called()
        media=Mock();media.headers={'Content-Type':'image/jpeg'};media.iter_content.return_value=[b'local-image']
        media.__enter__=Mock(return_value=media);media.__exit__=Mock(return_value=False)
        with patch.object(site.requests,'get',return_value=media) as download:
            image=self.client.get(first['entries'][1]['image'])
            self.assertEqual(image.data,b'local-image')
            cached=self.client.get(first['entries'][1]['image'])
            self.assertEqual(cached.data,b'local-image')
            download.assert_called_once()
            self.assertEqual(download.call_args.args[0],'https://cards.scryfall.io/front.jpg')

    def test_only_selected_cards_are_searched_and_progress_supports_multiple_batches(self):
        selected=[{'name':'Chosen '+str(i),'set':'Example','exact':True} for i in range(53)]
        with patch.object(site.threading,'Thread'):
            first=self.client.post('/import_job',json={'cardNames':selected}).get_json()
        url='/import_job/'+first['job_id']
        pending=self.client.get(url+'/progress').get_json()
        self.assertEqual(len(pending['cards']),50)
        self.assertTrue(all(c['state']=='pending' for c in pending['cards']))
        def lookup(name,store,strict=False):
            if name=='Chosen 0':
                return [{'name':name,'url':store['baseUrl']+'/product/1','store':store['storeName'],'set':'Example','inStock':1}]
            return []
        with patch.object(site,'lookup_card_at_store',side_effect=lookup) as check:
            site.run_import_job(first['job_id'],site.normalize_card_entries(selected[:50]))
            self.assertEqual({c.args[0] for c in check.call_args_list},{c['name'] for c in selected[:50]})
        done=self.client.get(url+'/progress').get_json()
        self.assertEqual(done['status'],'done')
        self.assertEqual(done['cards'][0]['state'],'available')
        self.assertEqual(done['cards'][1]['state'],'unavailable')
        self.assertIn('html',done)  # Existing freeform/text results still work.
        with patch.object(site.threading,'Thread'):
            next_job=self.client.post(url+'/next').get_json()
        tail=self.client.get('/import_job/'+next_job['job_id']+'/progress').get_json()
        self.assertEqual([c['name'] for c in tail['cards']],[c['name'] for c in selected[50:]])

    def test_query_form_opens_dedicated_gallery_without_removing_name_search(self):
        response=self.client.get('/import')
        self.assertEqual(response.status_code,200)
        for marker in [b'id="importForm"',b'id="scryfallForm"',b'action="/import/scryfall" method="get"']:
            self.assertIn(marker,response.data)
        self.assertNotIn(b'id="scryfall-cards"',response.data)
        gallery=self.client.get('/import/scryfall',query_string={'q':'t:dragon o:"draw"'})
        self.assertEqual(gallery.status_code,200)
        for marker in [b'Back to card lookup',b'id="scryfallQuery"',b'Update results',b'id="scryfall-cards"',b'id="gallery-search"',b'id="match-dialog"']:
            self.assertIn(marker,gallery.data)
        self.assertIn(b'value="t:dragon o:&#34;draw&#34;"',gallery.data)
        self.assertLess(gallery.data.index(b'id="scryfallQuery"'),gallery.data.index(b'id="scryfall-cards"'))
        self.assertGreater(gallery.data.index(b'id="gallery-search"'),gallery.data.index(b'id="scryfall-cards"'))
