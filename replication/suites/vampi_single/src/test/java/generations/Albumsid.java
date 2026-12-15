package generations;

import client.RestAssuredClient;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.BeforeClass;
import org.testng.annotations.Test;

public class Albumsid extends RestAssuredClient {

    private final String BASE_URL = "/albums";

    @BeforeClass
    public void setupDatabase() {
        Response response = get("/createdb", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void getAlbumById_HappyPath() {
        Response response = get(BASE_URL + "/1", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertNotNull(response.getBody().asString());
    }

    @Test
    public void getAlbumById_NotFound() {
        Response response = get(BASE_URL + "/9999", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 404);
    }

    @Test
    public void getAlbumById_InvalidId() {
        Response response = get(BASE_URL + "/abc", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void getAlbumById_EmptyId() {
        Response response = get(BASE_URL + "/", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 404);
    }

    @Test
    public void updateAlbum_HappyPath() {
        String payload = "{\"title\": \"Updated Album Title\"}";
        Response response = put(BASE_URL + "/1", null, null, payload);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertTrue(response.getBody().asString().contains("Updated Album Title"));
    }

    @Test
    public void updateAlbum_NotFound() {
        String payload = "{\"title\": \"Updated Album Title\"}";
        Response response = put(BASE_URL + "/9999", null, null, payload);
        Assert.assertEquals(response.getStatusCode(), 404);
    }

    @Test
    public void deleteAlbum_HappyPath() {
        Response response = delete(BASE_URL + "/1", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 204);
    }

    @Test
    public void deleteAlbum_NotFound() {
        Response response = delete(BASE_URL + "/9999", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 404);
    }

    @Test
    public void createAlbum_HappyPath() {
        String payload = "{\"title\": \"New Album Title\"}";
        Response response = post(BASE_URL, null, null, payload);
        Assert.assertEquals(response.getStatusCode(), 201);
        Assert.assertTrue(response.getBody().asString().contains("New Album Title"));
    }

    @Test
    public void createAlbum_BadRequest() {
        String payload = "{\"invalidField\": \"value\"}";
        Response response = post(BASE_URL, null, null, payload);
        Assert.assertEquals(response.getStatusCode(), 400);
    }
}